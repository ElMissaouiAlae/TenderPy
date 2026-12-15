import { useEffect, useState } from "react";

export type Load<T> = { kind: "loading" } | { kind: "error" } | { kind: "loaded"; data: T };

// Loads one section's data, again whenever a dependency changes. A newer
// request aborts the older one, so a slow answer never overwrites a newer one.
export function useLoad<T>(
  load: (signal: AbortSignal) => Promise<T>,
  deps: unknown[],
): Load<T> {
  const [state, setState] = useState<Load<T>>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    load(controller.signal)
      .then((data) => setState({ kind: "loaded", data }))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          console.error(error);
          setState({ kind: "error" });
        }
      });
    return () => controller.abort();
    // The caller lists what `load` depends on.
  }, deps);

  return state;
}
