import { Link, useSearchParams } from "react-router-dom";
import { loginUrl } from "../api.js";
import { signOut, useAuth } from "../useAuth.js";
import { LogoMark } from "../components/Logo.jsx";
import "./SignInPage.css";

// /signin?next=/repos/3  -> after GitHub, come back to /repos/3
// /signin?login_error=... -> the backend sends sign-in problems here
export default function SignInPage() {
  const auth = useAuth();
  const [params, setParams] = useSearchParams();
  const error = params.get("login_error");
  const next = params.get("next") || "/dashboard";

  let body;
  if (!auth) {
    body = <p className="signin-text">Checking...</p>;
  } else if (auth.signed_in) {
    body = (
      <>
        <p className="signin-text">
          You're signed in as <strong>{auth.user.login}</strong>.
        </p>
        <Link to={next} className="btn signin-btn">
          Continue
        </Link>
        <div className="signin-or">or</div>
        <button className="btn btn-ghost signin-btn" onClick={signOut}>
          Sign out
        </button>
      </>
    );
  } else if (!auth.configured) {
    body = (
      <>
        <p className="signin-text">
          GitHub sign-in isn't set up on this server yet. You can still document public repositories.
        </p>
        <Link to="/dashboard" className="btn signin-btn">
          Continue without signing in
        </Link>
      </>
    );
  } else {
    body = (
      <>
        <p className="signin-text">
          Document private repositories, keep them watched for new commits, and open pull requests.
        </p>
        <a href={loginUrl(next)} className="btn signin-btn">
          Continue with GitHub
        </a>
        <div className="signin-or">or</div>
        <Link to="/dashboard" className="btn btn-ghost signin-btn">
          Continue without signing in
        </Link>
        <p className="signin-note">
          DocSync asks for repository access so it can read private repos and open pull requests.
          Your token stays on this machine. Sign out any time.
        </p>
      </>
    );
  }

  return (
    <div className="signin-page">
      <Link to="/" className="signin-back">
        ← Back to home
      </Link>
      <div className="signin-card">
        <div className="signin-logo">
          <LogoMark size={24} />
        </div>
        <h1 className="signin-title">Sign in to DocSync</h1>
        {error && (
          <div className="error-box" style={{ marginTop: 18 }}>
            {error}{" "}
            <button className="btn btn-ghost" style={{ marginLeft: 8, padding: "3px 9px" }}
                    onClick={() => setParams({})}>
              Dismiss
            </button>
          </div>
        )}
        {body}
      </div>
    </div>
  );
}