import { Routes, Route } from "react-router-dom";
import Layout from "./components/Layout.jsx";
import HomePage from "./pages/HomePage.jsx";
import RepoPage from "./pages/RepoPage.jsx";
import RunPage from "./pages/RunPage.jsx";
import NotFound from "./pages/NotFound.jsx";

// Which page shows for which URL. Every page is wrapped in the shared Layout.
export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<HomePage />} />
        <Route path="/repos/:repoId" element={<RepoPage />} />
        <Route path="/runs/:runId" element={<RunPage />} />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}