"""Tests for indexing.pipeline, driven through IndexingPipeline.run(limit).

Docling runs for real on a tiny PDF fixture; S3, the embedder, the vector
store and the tender repository are fakes.
"""

import hashlib
import zipfile
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from core.models import Tender
from indexing.chunker import DoclingChunker
from indexing.embedder import EmbeddingQuotaExceededError
from indexing.models import DceFile, DceFileStatus, embedded_text
from indexing.pipeline import IndexingPipeline
from persistence.config import Settings
from persistence.exceptions import RepositoryError
from persistence.file_storage import S3DocumentStorage
from persistence.models import (
    INDEXABLE_LAST_STATUSES,
    INTERRUPTED_INDEXING_STATUSES,
    MAX_ATTEMPTS,
    Attempts,
    TenderStatus,
)

FIXTURES = Path(__file__).parent / "fixtures" / "indexing"
EMBEDDING_DIM = Settings(database_url="postgresql://unused").embedding_dim
RUN_START = datetime(2026, 12, 4, 2, 0, tzinfo=UTC)


class FakeS3Client:
    """S3 client serving zip archives by key, noting the work root's contents on each read."""

    def __init__(self, objects: dict[str, bytes], work_root: Path) -> None:
        self._objects = objects
        self._work_root = work_root
        self.work_root_listings: list[list[str]] = []

    def get_object(self, Bucket: str, Key: str) -> dict:
        self.work_root_listings.append(sorted(p.name for p in self._work_root.iterdir()))
        if Key not in self._objects:
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "Not found"}}, "GetObject"
            )
        return {"Body": BytesIO(self._objects[Key])}

    def put(self, key: str, content: bytes) -> None:
        self._objects[key] = content


class FakeEmbedder:
    """Deterministic embedder returning 1024-dim vectors derived from the text."""

    model_name = "fake-embedder"

    def embed(self, texts):
        vectors = []
        for text in texts:
            seed = hashlib.sha256(text.encode()).digest()
            vectors.append([seed[i % len(seed)] / 255 for i in range(EMBEDDING_DIM)])
        return vectors


class QuotaEmbedder(FakeEmbedder):
    """Fake embedder whose daily allowance runs out until `renew()` is called."""

    def __init__(self) -> None:
        self.exhausted = True

    def renew(self) -> None:
        self.exhausted = False

    def embed(self, texts):
        if self.exhausted:
            raise EmbeddingQuotaExceededError("daily free allocation of neurons used up")
        return super().embed(texts)


class InMemoryTenderRepository:
    """Tenders in record order; each entry is (tender, status) or (tender, FAILED, last_status)."""

    def __init__(self, tenders: list[tuple]) -> None:
        self._tenders = [tender for tender, *_ in tenders]
        self.statuses = {self._key(tender): status for tender, status, *_ in tenders}
        self.last_statuses = {
            self._key(tender): last[0] if last else None for tender, _, *last in tenders
        }
        self.history = {self._key(tender): [] for tender, *_ in tenders}
        self.index_attempts = {self._key(tender): 0 for tender, *_ in tenders}
        # Stored rows were last written by an earlier run unless a test says otherwise.
        self.updated_at = {self._key(tender): RUN_START - timedelta(days=1) for tender, *_ in tenders}

    @staticmethod
    def _key(tender: Tender) -> tuple:
        return tender.tender_id, tender.organization_acronym

    def find_for_indexing(
        self, limit: int | None = None, interrupted_before: datetime | None = None
    ) -> list[Tender]:
        matching = [
            t for t in self._tenders if self._indexable(self._key(t), interrupted_before)
        ]
        return matching if limit is None else matching[:limit]

    def _indexable(self, key: tuple, interrupted_before: datetime | None) -> bool:
        status = self.statuses[key]
        ready = status == TenderStatus.UPLOADED or (
            status == TenderStatus.FAILED and self.last_statuses[key] in INDEXABLE_LAST_STATUSES
        )
        interrupted = (
            interrupted_before is not None
            and status in INTERRUPTED_INDEXING_STATUSES
            and self.updated_at[key] < interrupted_before
        )
        return (ready or interrupted) and self.index_attempts[key] < MAX_ATTEMPTS

    def update_status(self, tender_id, organization_acronym, status, last_status=None):
        key = (tender_id, organization_acronym)
        self.statuses[key] = status
        self.last_statuses[key] = last_status
        self.history[key].append(status)
        if status == TenderStatus.CHUNKING:
            self.index_attempts[key] += 1
        return Attempts(download=0, index=self.index_attempts[key])


class FailingTenderRepository(InMemoryTenderRepository):
    """Raises like a lost database connection on status updates for one tender.

    With failing_status set, only updates to that status fail; with once,
    only the first such update fails.
    """

    def __init__(
        self,
        tenders: list[tuple],
        failing_key: tuple,
        failing_status: TenderStatus | None = None,
        once: bool = False,
    ) -> None:
        super().__init__(tenders)
        self._failing_key = failing_key
        self._failing_status = failing_status
        self._once = once
        self._failed = False

    def update_status(self, tender_id, organization_acronym, status, last_status=None):
        if (
            (tender_id, organization_acronym) == self._failing_key
            and self._failing_status in (None, status)
            and not (self._once and self._failed)
        ):
            self._failed = True
            raise RepositoryError("Failed to update tender status: connection lost")
        return super().update_status(tender_id, organization_acronym, status, last_status)


class InMemoryVectorStore:
    """DCE files kept as rows, like the dce_files table.

    A replace deletes the tender's rows and inserts the new set in a staged
    copy, committed only once every insert succeeds.
    """

    def __init__(self) -> None:
        self.rows: list[tuple[tuple, DceFile]] = []

    @property
    def files(self) -> dict[tuple, list[DceFile]]:
        files: dict[tuple, list[DceFile]] = {}
        for key, dce_file in self.rows:
            files.setdefault(key, []).append(dce_file)
        return files

    def replace_tender_files(self, tender: Tender, dce_files: Sequence[DceFile]) -> None:
        key = (tender.tender_id, tender.organization_acronym)
        staged = [row for row in self.rows if row[0] != key]
        for dce_file in dce_files:
            self._insert(staged, key, dce_file)
        self.rows = staged

    def _insert(self, staged: list, key: tuple, dce_file: DceFile) -> None:
        staged.append((key, dce_file))

    def search(self, query_embedding, embedding_model, limit=10):
        raise NotImplementedError


class FailingVectorStore(InMemoryVectorStore):
    """Fails the write for one tender after its first insert, as a broken transaction would.

    The failure lands mid-write (old rows deleted, one new row inserted), so
    nothing of the failed write is committed.
    """

    def __init__(self, failing_key: tuple | None) -> None:
        super().__init__()
        self.failing_key = failing_key

    def _insert(self, staged: list, key: tuple, dce_file: DceFile) -> None:
        super()._insert(staged, key, dce_file)
        if key == self.failing_key:
            raise RepositoryError("Failed to store DCE files: connection lost")


def zip_bytes(members: dict[str, bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in members.items():
            archive.writestr(name, content)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def chunker():
    return DoclingChunker(tokenizer_model="BAAI/bge-m3", max_tokens=512)


@pytest.fixture
def work_root(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    return root


class FakeClock:
    """A clock that stands still until a test moves it."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def build_pipeline(
    tenders,
    objects,
    work_root,
    chunker,
    embedder=None,
    repository=None,
    vector_store=None,
    clock=None,
):
    repository = repository or InMemoryTenderRepository(tenders)
    s3_client = FakeS3Client(objects, work_root)
    storage = S3DocumentStorage(
        Settings(database_url="postgresql://unused", s3_bucket_name="bucket"), s3_client
    )
    vector_store = vector_store or InMemoryVectorStore()
    pipeline = IndexingPipeline(
        repository=repository,
        document_storage=storage,
        chunker=chunker,
        embedder=embedder or FakeEmbedder(),
        vector_store=vector_store,
        work_root=work_root,
        clock=clock or FakeClock(RUN_START),
    )
    return pipeline, repository, vector_store, s3_client


def single_pdf_archive() -> bytes:
    return zip_bytes({"CPS.pdf": (FIXTURES / "cps.pdf").read_bytes()})


def test_uploaded_tender_with_a_single_pdf_reaches_indexed(work_root, chunker):
    tender = Tender(tender_id="T1", organization_acronym="ORG")
    pipeline, repository, vector_store, _ = build_pipeline(
        [(tender, TenderStatus.UPLOADED)],
        {"T1_ORG.zip": single_pdf_archive()},
        work_root,
        chunker,
    )

    pipeline.run(limit=5)

    assert repository.history[("T1", "ORG")] == [
        TenderStatus.CHUNKING,
        TenderStatus.CHUNKED,
        TenderStatus.EMBEDDING,
        TenderStatus.INDEXED,
    ]
    [dce_file] = vector_store.files[("T1", "ORG")]
    assert dce_file.path == "CPS.pdf"
    assert dce_file.file_type == "pdf"
    assert dce_file.status == DceFileStatus.CHUNKED
    assert dce_file.reason is None


def test_chunks_carry_citation_metadata_and_embeddings(work_root, chunker):
    tender = Tender(tender_id="T1", organization_acronym="ORG")
    pipeline, _, vector_store, _ = build_pipeline(
        [(tender, TenderStatus.UPLOADED)],
        {"T1_ORG.zip": single_pdf_archive()},
        work_root,
        chunker,
    )

    pipeline.run(limit=1)

    [dce_file] = vector_store.files[("T1", "ORG")]
    chunks = dce_file.chunks
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))
    assert len(chunks) == 2
    first, second = chunks
    assert "fourniture de materiel informatique" in first.text
    assert first.page_numbers == (1,)
    assert first.headings == ("Article 1 - Objet du marche",)
    assert "paiement" in second.text
    assert second.page_numbers == (2,)
    assert second.headings == ("Article 2 - Prix et paiement",)
    for chunk in chunks:
        assert chunk.embedding_model == "fake-embedder"
        assert len(chunk.embedding) == EMBEDDING_DIM


def test_limit_is_respected_and_only_uploaded_tenders_are_picked_in_order(work_root, chunker):
    tenders = [
        (Tender(tender_id="A", organization_acronym="ORG"), TenderStatus.DISCOVERED),
        (Tender(tender_id="B", organization_acronym="ORG"), TenderStatus.UPLOADED),
        (Tender(tender_id="C", organization_acronym="ORG"), TenderStatus.INDEXED),
        (Tender(tender_id="D", organization_acronym="ORG"), TenderStatus.UPLOADED),
        (Tender(tender_id="E", organization_acronym="ORG"), TenderStatus.UPLOADED),
    ]
    archive = single_pdf_archive()
    pipeline, repository, vector_store, _ = build_pipeline(
        tenders,
        {f"{key}_ORG.zip": archive for key in "ABCDE"},
        work_root,
        chunker,
    )

    pipeline.run(limit=2)

    assert list(vector_store.files) == [("B", "ORG"), ("D", "ORG")]
    assert repository.statuses[("B", "ORG")] == TenderStatus.INDEXED
    assert repository.statuses[("D", "ORG")] == TenderStatus.INDEXED
    assert repository.statuses[("E", "ORG")] == TenderStatus.UPLOADED
    assert repository.statuses[("A", "ORG")] == TenderStatus.DISCOVERED
    assert repository.history[("C", "ORG")] == []


def test_temp_folder_exists_only_while_its_tender_is_processed(work_root, chunker):
    tenders = [
        (Tender(tender_id="T1", organization_acronym="ORG"), TenderStatus.UPLOADED),
        (Tender(tender_id="T2", organization_acronym="ORG"), TenderStatus.UPLOADED),
    ]
    archive = single_pdf_archive()
    pipeline, _, _, s3_client = build_pipeline(
        tenders,
        {"T1_ORG.zip": archive, "T2_ORG.zip": archive},
        work_root,
        chunker,
    )

    pipeline.run(limit=2)

    # One per-tender folder while each tender is processed, never two at once.
    assert [len(listing) for listing in s3_client.work_root_listings] == [1, 1]
    assert s3_client.work_root_listings[0] != s3_client.work_root_listings[1]
    assert list(work_root.iterdir()) == []


def test_without_a_limit_every_ready_tender_is_indexed_and_counted(work_root, chunker):
    tenders = [
        (Tender(tender_id=key, organization_acronym="ORG"), TenderStatus.UPLOADED)
        for key in "ABC"
    ]
    archive = single_pdf_archive()
    pipeline, repository, _, _ = build_pipeline(
        tenders,
        {"A_ORG.zip": archive, "C_ORG.zip": archive},
        work_root,
        chunker,
    )

    summary = pipeline.run()

    assert repository.statuses[("A", "ORG")] == TenderStatus.INDEXED
    assert repository.statuses[("B", "ORG")] == TenderStatus.FAILED
    assert repository.statuses[("C", "ORG")] == TenderStatus.INDEXED
    assert (summary.indexed, summary.failed) == (2, 1)


def run_single_tender(archive: bytes, work_root, chunker):
    tender = Tender(tender_id="T1", organization_acronym="ORG")
    pipeline, repository, vector_store, _ = build_pipeline(
        [(tender, TenderStatus.UPLOADED)], {"T1_ORG.zip": archive}, work_root, chunker
    )
    pipeline.run(limit=1)
    files = {dce_file.path: dce_file for dce_file in vector_store.files[("T1", "ORG")]}
    return repository.statuses[("T1", "ORG")], files


def test_nested_zips_are_extracted_recursively_with_their_nesting_in_the_path(
    work_root, chunker
):
    pdf = (FIXTURES / "cps.pdf").read_bytes()
    archive = zip_bytes(
        {
            "CPS.pdf": pdf,
            "annexes.zip": zip_bytes(
                {"RC.pdf": pdf, "lots/deep.zip": zip_bytes({"BPU.pdf": pdf})}
            ),
        }
    )

    status, files = run_single_tender(archive, work_root, chunker)

    assert status == TenderStatus.INDEXED
    assert list(files) == [
        "CPS.pdf",
        "annexes.zip/RC.pdf",
        "annexes.zip/lots/deep.zip/BPU.pdf",
    ]
    for dce_file in files.values():
        assert dce_file.status == DceFileStatus.CHUNKED
        assert dce_file.file_type == "pdf"
        assert dce_file.chunks


def test_unsupported_dce_file_is_skipped_with_a_reason_and_no_chunks(work_root, chunker):
    archive = zip_bytes({"plans/plan.dwg": b"AC1027\x00\x00binary drawing\x01\x02"})

    status, files = run_single_tender(archive, work_root, chunker)

    assert status == TenderStatus.INDEXED
    dce_file = files["plans/plan.dwg"]
    assert dce_file.status == DceFileStatus.SKIPPED
    assert dce_file.file_type == "dwg"
    assert dce_file.reason
    assert dce_file.chunks == []


def test_image_dce_file_is_skipped_since_ocr_is_off(work_root, chunker):
    archive = zip_bytes({"signature.png": b"\x89PNG\r\n\x1a\n" + b"\x00" * 20})

    _, files = run_single_tender(archive, work_root, chunker)

    assert files["signature.png"].status == DceFileStatus.SKIPPED


def test_corrupt_pdf_is_failed_with_the_error_and_no_chunks(work_root, chunker):
    archive = zip_bytes({"CCAP.pdf": b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\ntruncated"})

    status, files = run_single_tender(archive, work_root, chunker)

    assert status == TenderStatus.INDEXED
    dce_file = files["CCAP.pdf"]
    assert dce_file.status == DceFileStatus.FAILED
    assert dce_file.reason
    assert dce_file.chunks == []


def test_corrupt_nested_zip_is_failed_without_failing_the_tender(work_root, chunker):
    archive = zip_bytes(
        {"CPS.pdf": (FIXTURES / "cps.pdf").read_bytes(), "annexes.zip": b"not a zip"}
    )

    status, files = run_single_tender(archive, work_root, chunker)

    assert status == TenderStatus.INDEXED
    assert files["CPS.pdf"].status == DceFileStatus.CHUNKED
    nested = files["annexes.zip"]
    assert nested.status == DceFileStatus.FAILED
    assert nested.file_type == "zip"
    assert nested.reason
    assert nested.chunks == []


def test_tender_with_good_skipped_and_failed_files_reaches_indexed(work_root, chunker):
    archive = zip_bytes(
        {
            "CPS.pdf": (FIXTURES / "cps.pdf").read_bytes(),
            "plan.dwg": b"AC1027\x00\x00binary drawing\x01\x02",
            "CCAP.pdf": b"%PDF-1.4\ntruncated",
        }
    )

    tender = Tender(tender_id="T1", organization_acronym="ORG")
    pipeline, repository, vector_store, _ = build_pipeline(
        [(tender, TenderStatus.UPLOADED)], {"T1_ORG.zip": archive}, work_root, chunker
    )
    pipeline.run(limit=1)

    assert repository.history[("T1", "ORG")] == [
        TenderStatus.CHUNKING,
        TenderStatus.CHUNKED,
        TenderStatus.EMBEDDING,
        TenderStatus.INDEXED,
    ]
    files = {f.path: f for f in vector_store.files[("T1", "ORG")]}
    assert {path: f.status for path, f in files.items()} == {
        "CPS.pdf": DceFileStatus.CHUNKED,
        "plan.dwg": DceFileStatus.SKIPPED,
        "CCAP.pdf": DceFileStatus.FAILED,
    }
    assert len(files["CPS.pdf"].chunks) == 2
    assert list(work_root.iterdir()) == []


def corrupt_member(archive: bytes, name: str) -> bytes:
    """Flip a byte of a stored member's data so reading it fails its CRC check."""
    with zipfile.ZipFile(BytesIO(archive)) as zip_file:
        info = zip_file.getinfo(name)
    data_start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    corrupted = bytearray(archive)
    corrupted[data_start] ^= 0xFF
    return bytes(corrupted)


def test_unreadable_members_are_failed_while_their_siblings_are_still_chunked(
    work_root, chunker
):
    pdf = (FIXTURES / "cps.pdf").read_bytes()
    annexes = corrupt_member(zip_bytes({"RC.pdf": pdf, "BPU.pdf": pdf}), "BPU.pdf")
    archive = corrupt_member(
        zip_bytes({"CPS.pdf": pdf, "CCAP.pdf": pdf, "annexes.zip": annexes}), "CCAP.pdf"
    )

    status, files = run_single_tender(archive, work_root, chunker)

    assert status == TenderStatus.INDEXED
    assert {path: f.status for path, f in files.items()} == {
        "CPS.pdf": DceFileStatus.CHUNKED,
        "CCAP.pdf": DceFileStatus.FAILED,
        "annexes.zip/RC.pdf": DceFileStatus.CHUNKED,
        "annexes.zip/BPU.pdf": DceFileStatus.FAILED,
    }
    assert files["CCAP.pdf"].reason
    assert files["annexes.zip/BPU.pdf"].reason


SUCCESS_HISTORY = [
    TenderStatus.CHUNKING,
    TenderStatus.CHUNKED,
    TenderStatus.EMBEDDING,
    TenderStatus.INDEXED,
]


def two_tenders():
    return [
        (Tender(tender_id="T1", organization_acronym="ORG"), TenderStatus.UPLOADED),
        (Tender(tender_id="T2", organization_acronym="ORG"), TenderStatus.UPLOADED),
    ]


def test_s3_failure_fails_the_tender_with_last_status_uploaded_and_the_batch_continues(
    work_root, chunker
):
    pipeline, repository, vector_store, _ = build_pipeline(
        two_tenders(), {"T2_ORG.zip": single_pdf_archive()}, work_root, chunker
    )

    pipeline.run(limit=2)

    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.UPLOADED
    assert ("T1", "ORG") not in vector_store.files
    assert repository.history[("T2", "ORG")] == SUCCESS_HISTORY
    assert repository.last_statuses[("T2", "ORG")] is None
    assert list(work_root.iterdir()) == []


def test_a_tender_that_keeps_failing_is_tried_3_times_across_3_runs_then_abandoned(
    work_root, chunker
):
    pipeline, repository, _, _ = build_pipeline(
        two_tenders(), {"T2_ORG.zip": single_pdf_archive()}, work_root, chunker
    )

    summaries = [pipeline.run() for _ in range(4)]

    assert [(s.failed, s.abandoned) for s in summaries] == [(1, 0), (1, 0), (1, 1), (0, 0)]
    assert repository.history[("T1", "ORG")].count(TenderStatus.CHUNKING) == 3
    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    assert repository.statuses[("T2", "ORG")] == TenderStatus.INDEXED


def test_unreadable_top_level_archive_fails_the_tender_with_last_status_uploaded(
    work_root, chunker
):
    pipeline, repository, vector_store, _ = build_pipeline(
        two_tenders(),
        {"T1_ORG.zip": b"this is not a zip", "T2_ORG.zip": single_pdf_archive()},
        work_root,
        chunker,
    )

    pipeline.run(limit=2)

    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.UPLOADED
    assert ("T1", "ORG") not in vector_store.files
    assert repository.statuses[("T2", "ORG")] == TenderStatus.INDEXED
    assert list(work_root.iterdir()) == []


def test_database_failure_while_storing_fails_the_tender_with_last_status_chunked(
    work_root, chunker
):
    archive = single_pdf_archive()
    pipeline, repository, vector_store, _ = build_pipeline(
        two_tenders(),
        {"T1_ORG.zip": archive, "T2_ORG.zip": archive},
        work_root,
        chunker,
        vector_store=FailingVectorStore(failing_key=("T1", "ORG")),
    )

    pipeline.run(limit=2)

    assert repository.history[("T1", "ORG")] == [
        TenderStatus.CHUNKING,
        TenderStatus.CHUNKED,
        TenderStatus.EMBEDDING,
        TenderStatus.FAILED,
    ]
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.CHUNKED
    assert ("T1", "ORG") not in vector_store.files
    assert repository.statuses[("T2", "ORG")] == TenderStatus.INDEXED
    assert list(work_root.iterdir()) == []


def test_tender_whose_status_cannot_be_written_does_not_stop_the_batch(work_root, chunker):
    archive = single_pdf_archive()
    tenders = two_tenders()
    pipeline, repository, _, _ = build_pipeline(
        tenders,
        {"T1_ORG.zip": archive, "T2_ORG.zip": archive},
        work_root,
        chunker,
        repository=FailingTenderRepository(tenders, failing_key=("T1", "ORG")),
    )

    pipeline.run(limit=2)

    assert repository.statuses[("T1", "ORG")] == TenderStatus.UPLOADED
    assert repository.statuses[("T2", "ORG")] == TenderStatus.INDEXED
    assert list(work_root.iterdir()) == []


def test_failed_tender_is_retried_on_the_next_run_and_its_last_status_cleared(
    work_root, chunker
):
    pipeline, repository, _, s3_client = build_pipeline(
        [(Tender(tender_id="T1", organization_acronym="ORG"), TenderStatus.UPLOADED)],
        {},
        work_root,
        chunker,
    )
    pipeline.run(limit=1)
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.UPLOADED

    # The archive is back in S3 by the next run.
    s3_client.put("T1_ORG.zip", single_pdf_archive())
    repository.history[("T1", "ORG")].clear()
    pipeline.run(limit=1)

    assert repository.history[("T1", "ORG")] == SUCCESS_HISTORY
    assert repository.last_statuses[("T1", "ORG")] is None


@pytest.mark.parametrize(
    "last_status",
    [
        TenderStatus.UPLOADED,
        TenderStatus.CHUNKING,
        TenderStatus.CHUNKED,
        TenderStatus.EMBEDDING,
    ],
)
def test_failed_tender_from_upload_onwards_is_eligible_and_restarts_from_the_download(
    work_root, chunker, last_status
):
    pipeline, repository, vector_store, _ = build_pipeline(
        [(Tender(tender_id="T1", organization_acronym="ORG"), TenderStatus.FAILED, last_status)],
        {"T1_ORG.zip": single_pdf_archive()},
        work_root,
        chunker,
    )

    pipeline.run(limit=1)

    assert repository.history[("T1", "ORG")] == SUCCESS_HISTORY
    assert repository.last_statuses[("T1", "ORG")] is None
    assert vector_store.files[("T1", "ORG")]


def test_failed_tenders_before_upload_are_not_picked_and_eligible_ones_share_the_limit(
    work_root, chunker
):
    tenders = [
        (Tender(tender_id="A", organization_acronym="ORG"), TenderStatus.FAILED,
         TenderStatus.DOWNLOADING),
        (Tender(tender_id="B", organization_acronym="ORG"), TenderStatus.FAILED,
         TenderStatus.CHUNKED),
        (Tender(tender_id="C", organization_acronym="ORG"), TenderStatus.UPLOADED),
        (Tender(tender_id="D", organization_acronym="ORG"), TenderStatus.UPLOADED),
    ]
    archive = single_pdf_archive()
    pipeline, repository, vector_store, _ = build_pipeline(
        tenders, {f"{key}_ORG.zip": archive for key in "ABCD"}, work_root, chunker
    )

    pipeline.run(limit=2)

    assert list(vector_store.files) == [("B", "ORG"), ("C", "ORG")]
    assert repository.history[("A", "ORG")] == []
    assert repository.last_statuses[("A", "ORG")] == TenderStatus.DOWNLOADING
    assert repository.statuses[("D", "ORG")] == TenderStatus.UPLOADED


def multi_file_archive() -> bytes:
    pdf = (FIXTURES / "cps.pdf").read_bytes()
    return zip_bytes(
        {
            "CPS.pdf": pdf,
            "annexes.zip": zip_bytes({"RC.pdf": pdf}),
            "plan.dwg": b"AC1027\x00\x00binary drawing\x01\x02",
        }
    )


def build_reindexed_pipeline(work_root, chunker, vector_store=None):
    """A tender whose DCE files are stored but whose INDEXED write fails on the first run.

    The tender is left FAILED after CHUNKED with its DCE files in the store,
    so the next run re-indexes a tender that already has files and chunks.
    """
    tenders = [(Tender(tender_id="T1", organization_acronym="ORG"), TenderStatus.UPLOADED)]
    return build_pipeline(
        tenders,
        {"T1_ORG.zip": multi_file_archive()},
        work_root,
        chunker,
        repository=FailingTenderRepository(
            tenders, failing_key=("T1", "ORG"), failing_status=TenderStatus.INDEXED, once=True
        ),
        vector_store=vector_store,
    )


def file_and_chunk_counts(dce_files: list[DceFile]) -> tuple[int, int]:
    return len(dce_files), sum(len(dce_file.chunks) for dce_file in dce_files)


def test_reindexing_a_tender_replaces_its_files_and_chunks_instead_of_duplicating_them(
    work_root, chunker
):
    pipeline, repository, vector_store, _ = build_reindexed_pipeline(work_root, chunker)
    pipeline.run(limit=1)
    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    first_run_files = vector_store.files[("T1", "ORG")]
    assert file_and_chunk_counts(first_run_files) == (3, 4)

    pipeline.run(limit=1)

    assert repository.statuses[("T1", "ORG")] == TenderStatus.INDEXED
    assert vector_store.files[("T1", "ORG")] == first_run_files


def test_failure_while_rewriting_a_tender_leaves_its_previous_files_and_chunks_intact(
    work_root, chunker
):
    pipeline, repository, vector_store, _ = build_reindexed_pipeline(
        work_root, chunker, vector_store=FailingVectorStore(failing_key=None)
    )
    pipeline.run(limit=1)
    first_run_files = vector_store.files[("T1", "ORG")]

    vector_store.failing_key = ("T1", "ORG")
    pipeline.run(limit=1)

    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.CHUNKED
    assert vector_store.files[("T1", "ORG")] == first_run_files


class SlowTenderRepository(InMemoryTenderRepository):
    """Each tender takes an hour of the clock from the moment it starts chunking."""

    def __init__(self, tenders: list[tuple], clock: FakeClock) -> None:
        super().__init__(tenders)
        self._clock = clock

    def update_status(self, tender_id, organization_acronym, status, last_status=None):
        if status == TenderStatus.CHUNKING:
            self._clock.now += timedelta(hours=1)
        return super().update_status(tender_id, organization_acronym, status, last_status)


def test_once_the_time_budget_ends_no_new_tender_starts_but_the_one_in_progress_finishes(
    work_root, chunker
):
    tenders = [
        (Tender(tender_id=key, organization_acronym="ORG"), TenderStatus.UPLOADED)
        for key in ("T1", "T2", "T3")
    ]
    clock = FakeClock(RUN_START)
    archive = single_pdf_archive()
    pipeline, repository, _, _ = build_pipeline(
        tenders,
        {f"{key}_ORG.zip": archive for key in ("T1", "T2", "T3")},
        work_root,
        chunker,
        repository=SlowTenderRepository(tenders, clock),
        clock=clock,
    )

    # T1 starts before the time budget ends and runs past it.
    summary = pipeline.run(budget_ends_at=RUN_START + timedelta(minutes=30))

    assert repository.history[("T1", "ORG")] == SUCCESS_HISTORY
    assert repository.history[("T2", "ORG")] == []
    assert repository.history[("T3", "ORG")] == []
    assert (summary.indexed, summary.failed, summary.not_reached_by_time_budget) == (1, 0, 2)


def test_running_out_of_embedding_allowance_fails_the_tender_at_chunked_and_stops_the_run(
    work_root, chunker
):
    keys = ("T1", "T2", "T3")
    tenders = [
        (Tender(tender_id=key, organization_acronym="ORG"), TenderStatus.UPLOADED)
        for key in keys
    ]
    embedder = QuotaEmbedder()
    archive = single_pdf_archive()
    pipeline, repository, vector_store, _ = build_pipeline(
        tenders,
        {f"{key}_ORG.zip": archive for key in keys},
        work_root,
        chunker,
        embedder=embedder,
    )

    summary = pipeline.run()

    assert repository.statuses[("T1", "ORG")] == TenderStatus.FAILED
    assert repository.last_statuses[("T1", "ORG")] == TenderStatus.CHUNKED
    assert repository.history[("T2", "ORG")] == []
    assert repository.history[("T3", "ORG")] == []
    assert (summary.indexed, summary.failed, summary.not_reached_by_embedding_quota) == (0, 1, 2)

    # Next day: the allowance is renewed and the next run resumes every tender.
    embedder.renew()
    summary = pipeline.run()

    assert all(repository.statuses[(key, "ORG")] == TenderStatus.INDEXED for key in keys)
    assert set(vector_store.files) == {(key, "ORG") for key in keys}
    assert summary.indexed == 3


@pytest.mark.parametrize(
    "status", [TenderStatus.CHUNKING, TenderStatus.CHUNKED, TenderStatus.EMBEDDING]
)
def test_a_tender_left_mid_indexing_by_an_earlier_run_is_indexed_and_uses_an_attempt(
    work_root, chunker, status
):
    tenders = [
        (Tender(tender_id="EARLIER", organization_acronym="ORG"), status),
        (Tender(tender_id="THIS-RUN", organization_acronym="ORG"), status),
    ]
    archive = single_pdf_archive()
    pipeline, repository, _, _ = build_pipeline(
        tenders,
        {"EARLIER_ORG.zip": archive, "THIS-RUN_ORG.zip": archive},
        work_root,
        chunker,
    )
    repository.index_attempts[("EARLIER", "ORG")] = 1
    # Another run moved this one after this run started: it is not interrupted.
    repository.updated_at[("THIS-RUN", "ORG")] = RUN_START + timedelta(seconds=1)

    summary = pipeline.run()

    assert repository.history[("EARLIER", "ORG")] == SUCCESS_HISTORY
    assert repository.index_attempts[("EARLIER", "ORG")] == 2
    assert repository.history[("THIS-RUN", "ORG")] == []
    assert summary.indexed == 1


def test_stored_headings_and_text_rebuild_the_exact_text_that_was_embedded(chunker):
    text_chunks = chunker.chunk(FIXTURES / "cps.pdf")

    assert any(chunk.headings for chunk in text_chunks)
    for chunk in text_chunks:
        assert embedded_text(chunk.headings, chunk.text) == chunk.embedding_text
