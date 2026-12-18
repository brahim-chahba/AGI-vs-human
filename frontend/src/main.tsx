import { StrictMode, Suspense, lazy } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import "./styles.css";
import Play from "./pages/Play";

// Presenter-only code is split out of the phone bundle.
const HostHome = lazy(() => import("./pages/HostHome"));
const HostGame = lazy(() => import("./pages/HostGame"));
const Show = lazy(() => import("./pages/Show"));
const Review = lazy(() => import("./pages/Review"));
const PublicResults = lazy(() => import("./pages/PublicResults"));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter>
      <Suspense fallback={null}>
        <Routes>
          <Route path="/" element={<Play />} />
          <Route path="/host" element={<HostHome />} />
          <Route path="/host/review/:gameId" element={<Review />} />
          <Route path="/host/:gameId" element={<HostGame />} />
          <Route path="/show" element={<Show />} />
          <Route path="/show/:code" element={<Show />} />
          <Route path="/results" element={<PublicResults />} />
          <Route path="*" element={<Play />} />
        </Routes>
      </Suspense>
    </BrowserRouter>
  </StrictMode>,
);
