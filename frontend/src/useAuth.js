import { useSyncExternalStore } from "react";
import { api } from "./api.js";

// Who is signed in, shared by every component that calls useAuth().
// It lives outside React, so the top bar and the home page always agree,
// and /api/auth/me is asked only once (not once per component).
//   null                       -> still loading
//   { configured, signed_in, user }
//   { ..., offline: true }     -> backend was unreachable

let current = null;
let loading = null;
const listeners = new Set();

function publish(next) {
  current = next;
  listeners.forEach((notify) => notify());
}

export function refreshAuth() {
  if (!loading) {
    loading = api
      .me()
      .then(publish)
      .catch(() => publish({ configured: false, signed_in: false, user: null, offline: true }))
      .finally(() => {
        loading = null;
      });
  }
  return loading;
}

// Called by the health check: if the backend was down when the page loaded, ask again
export function retryAuthIfOffline() {
  if (current?.offline) refreshAuth();
}

export async function signOut() {
  try {
    await api.logout();
  } finally {
    publish({ ...(current || {}), signed_in: false, user: null });
  }
}

function subscribe(notify) {
  listeners.add(notify);
  if (!current && !loading) refreshAuth();
  return () => listeners.delete(notify);
}

function getSnapshot() {
  return current;
}

export function useAuth() {
  return useSyncExternalStore(subscribe, getSnapshot);
}