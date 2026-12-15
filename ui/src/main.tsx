import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router";

import { Layout } from "./components/Layout";
import { ScrollToTop } from "./components/ScrollToTop";
import { InsightsPage } from "./pages/InsightsPage";
import { LandingPage } from "./pages/LandingPage";
import { TenderDetailPage } from "./pages/TenderDetailPage";
import { TenderListPage } from "./pages/TenderListPage";
import "@fontsource-variable/inter";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <ScrollToTop />
      <Routes>
        {/* No sidebar: the landing page sits outside the app layout. */}
        <Route index element={<LandingPage />} />
        <Route element={<Layout />}>
          <Route path="tenders" element={<TenderListPage />} />
          <Route path="tenders/:id" element={<TenderDetailPage />} />
          <Route path="insights" element={<InsightsPage />} />
        </Route>
      </Routes>
    </BrowserRouter>
  </StrictMode>,
);
