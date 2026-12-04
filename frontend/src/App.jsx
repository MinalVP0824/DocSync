import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout.jsx";
import CodeTrail from "./components/CodeTrail.jsx";
import LandingPage from "./pages/LandingPage.jsx";
import SignInPage from "./pages/SignInPage.jsx";
import HomePage from "./pages/HomePage.jsx";
import RepoPage from "./pages/RepoPage.jsx";
import RunPage from "./pages/RunPage.jsx";
import NotFound from "./pages/NotFound.jsx";

// Pages:
//   /            landing page (its own top bar)
//   /signin      sign-in page
//   /dashboard   the app: URL form, your repositories, documented repositories
//   /repos/:id   docs viewer          /runs/:id   live run
export default function App() {
  return (
    <>
      <CodeTrail />
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/signin" element={<SignInPage />} />
        <Route element={<Layout />}>
          <Route path="/dashboard" element={<HomePage />} />
          <Route path="/repos/:repoId" element={<RepoPage />} />
          <Route path="/runs/:runId" element={<RunPage />} />
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </>
  );
}