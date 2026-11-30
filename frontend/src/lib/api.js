const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8080";

/**
 * Every function below takes a Clerk session token as its first argument.
 * Get one in a component with `const { getToken } = useAuth()` and call
 * `await getToken()` right before each request — Clerk caches/refreshes it
 * cheaply, so calling it per-request is fine and keeps the token fresh.
 */
function authHeaders(token, extra = {}) {
  return {
    ...extra,
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
}

export async function fetchUsage(token) {
  const res = await fetch(`${API_BASE}/usage`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new Error("Could not fetch usage.");
  return res.json();
}

export async function fetchConversations(token) {
  const res = await fetch(`${API_BASE}/conversations`, {
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to load conversations");
  return res.json();
}

export async function fetchHistory(token, threadId) {
  const res = await fetch(`${API_BASE}/history/${threadId}`, {
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to load chat history");
  return res.json();
}

/**
 * Renames a conversation: PATCH /conversations/:threadId  body: { title }
 */
export async function renameConversation(token, threadId, title) {
  const res = await fetch(`${API_BASE}/conversations/${threadId}`, {
    method: "PATCH",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({ title }),
  });
  if (!res.ok) throw new Error("Failed to rename conversation");
  return res.json();
}

/**
 * Permanently deletes a conversation: DELETE /conversations/:threadId
 */
export async function deleteConversation(token, threadId) {
  const res = await fetch(`${API_BASE}/conversations/${threadId}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to delete conversation");
  return res.json().catch(() => ({}));
}

/**
 * Fetches the signed-in user's saved job-search preferences.
 * Returns { configured: false } if nothing has been saved yet.
 */
export async function getJobPreferences(token) {
  const res = await fetch(`${API_BASE}/job-preferences`, {
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to load job preferences");
  return res.json();
}

/**
 * Saves (or updates) the signed-in user's job-search preferences.
 * body: { role, location?, country?, max_days_old?, results_per_page?,
 *         min_salary?, job_type?, remote_only?, keywords_exclude? }
 */
export async function saveJobPreferences(token, preferences) {
  const res = await fetch(`${API_BASE}/job-preferences`, {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify(preferences),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || "Failed to save job preferences");
  }
  return res.json();
}

/**
 * Fetches the signed-in user's parsed resume (skills, experience,
 * education, projects, preferred_roles). Returns { configured: false } if
 * nothing has been uploaded yet.
 */
export async function getResume(token) {
  const res = await fetch(`${API_BASE}/resume`, {
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to load resume");
  return res.json();
}

/**
 * Uploads a resume file (PDF, DOCX, or TXT) for parsing. Replaces any
 * previously uploaded resume. `file` is a browser File object, e.g. from
 * an <input type="file"> change event.
 */
export async function uploadResume(token, file) {
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${API_BASE}/resume`, {
    method: "POST",
    // No Content-Type here — the browser sets the multipart boundary
    // itself based on the FormData body, and overriding it breaks the
    // upload.
    headers: authHeaders(token),
    body: formData,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || "Failed to upload resume");
  }
  return res.json();
}

/**
 * Removes the signed-in user's stored resume.
 */
export async function deleteResume(token) {
  const res = await fetch(`${API_BASE}/resume`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to remove resume");
  return res.json();
}

/**
 * Hand-edits the signed-in user's resume: preferred roles, years of
 * experience, and skills (add or delete one). Always send the FULL current
 * lists, not a diff — an empty skills array clears every skill.
 * body: { skills: string[], preferred_roles: string[], experience_years: number|null }
 */
export async function updateResumeDetails(token, updates) {
  const res = await fetch(`${API_BASE}/resume`, {
    method: "PATCH",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify(updates),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || "Failed to update resume");
  }
  return res.json();
}

/**
 * Reads the backend's { error } message from a failed response, falling back
 * to a generic one.
 */
async function readError(res, fallback) {
  const body = await res.json().catch(() => ({}));
  return body.error || fallback;
}

// ---------------------------------------------------------------------------
// Daily job digest — one email a day with the user's best NEW job matches, at
// a time (and in a timezone) they choose. The address must be confirmed from a
// link we email before anything is sent. See backend digest_routes.py.
// ---------------------------------------------------------------------------

/**
 * Current digest settings + status. Returns { configured: false, ... } when
 * the user hasn't set one up. Always includes `email_service_ready` (is SMTP
 * configured on the server?) and `has_job_preferences` (is there a role to
 * search for?). When configured: to_email, email_confirmed, enabled,
 * send_time ("HH:MM"), timezone (IANA), max_jobs, last_status, last_sent_on.
 */
export async function getDigest(token) {
  const res = await fetch(`${API_BASE}/digest`, { headers: authHeaders(token) });
  if (!res.ok) throw new Error(await readError(res, "Failed to load daily email settings"));
  return res.json();
}

/**
 * Creates or updates the digest.
 * body: { to_email, send_time: "HH:MM", timezone, max_jobs, enabled }
 * Changing the address triggers a new confirmation email (response has
 * `confirmation_sent: true`).
 */
export async function saveDigest(token, settings) {
  const res = await fetch(`${API_BASE}/digest`, {
    method: "PUT",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify(settings),
  });
  if (!res.ok) throw new Error(await readError(res, "Failed to save daily email settings"));
  return res.json();
}

/** Removes the digest subscription entirely. */
export async function deleteDigest(token) {
  const res = await fetch(`${API_BASE}/digest`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error(await readError(res, "Failed to remove daily email"));
  return res.json();
}

/** Sends today's digest to the (confirmed) address right now. Throttled server-side. */
export async function sendTestDigest(token) {
  const res = await fetch(`${API_BASE}/digest/test`, {
    method: "POST",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error(await readError(res, "Failed to send the test email"));
  return res.json();
}

/** Re-sends the "confirm your address" email. Throttled server-side. */
export async function resendDigestConfirmation(token) {
  const res = await fetch(`${API_BASE}/digest/resend-confirmation`, {
    method: "POST",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error(await readError(res, "Failed to resend the confirmation email"));
  return res.json();
}

/**
 * Derives a stable id for a job listing so it can be saved/looked-up later.
 * None of the job sources (Adzuna, RemoteOK, Remotive, RSS) hand back a
 * real id of their own, so this mirrors the backend's job_id computation
 * (see app.py) exactly: the listing's URL when it has one, otherwise a
 * lowercase "title::company::location" fallback. Keep this in sync with
 * the backend if either side ever changes.
 */
export function computeJobId(job) {
  const url = (job?.url || "").trim();
  if (url) return url;
  const title = (job?.title || "").trim().toLowerCase();
  const company = (job?.company || "").trim().toLowerCase();
  const location = (job?.location || "").trim().toLowerCase();
  return `${title}::${company}::${location}`;
}

/**
 * Fetches the signed-in user's bookmarked jobs, most recently saved first.
 */
export async function fetchSavedJobs(token) {
  const res = await fetch(`${API_BASE}/saved-jobs`, {
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to load saved jobs");
  return res.json();
}

/**
 * Bookmarks a job listing. Pass the full job object as returned by a chat
 * search (title, company, url, etc.) — job_id is computed and attached
 * automatically.
 */
export async function saveJob(token, job) {
  const res = await fetch(`${API_BASE}/saved-jobs`, {
    method: "POST",
    headers: authHeaders(token, { "Content-Type": "application/json" }),
    body: JSON.stringify({ ...job, job_id: computeJobId(job) }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || "Failed to save job");
  }
  return res.json();
}

/**
 * Removes a job from the signed-in user's saved list.
 */
export async function deleteSavedJob(token, jobId) {
  const res = await fetch(`${API_BASE}/saved-jobs?job_id=${encodeURIComponent(jobId)}`, {
    method: "DELETE",
    headers: authHeaders(token),
  });
  if (!res.ok) throw new Error("Failed to remove saved job");
  return res.json().catch(() => ({}));
}

/**
 * Reads a server-sent-events response from the chat endpoints and dispatches
 * each frame to the matching handler. Shared by streamChat and resumeChat.
 *
 * Frames the backend can send:
 *   { token }            a piece of the assistant's reply
 *   { jobs, count, page_size }   search results, rendered as job cards
 *   { saved_job }        the agent bookmarked a job (so the UI can flip its icon)
 *   { approval }         the run PAUSED: show an approval card (see ApprovalCard)
 *   { error } / { done: true }
 *
 * onDone is guaranteed to fire exactly once - even if the connection drops
 * before the server's final frame - so callers can always clear their
 * "streaming" state.
 */
async function readChatStream(res, { onToken, onJobs, onSavedJob, onApproval, onError, onDone }) {
  if (!res.ok || !res.body) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || `Request failed with status ${res.status}`);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finished = false;

  const finish = () => {
    if (finished) return;
    finished = true;
    onDone?.();
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) break;

    buffer += decoder.decode(value, { stream: true });

    const frames = buffer.split("\n\n");
    buffer = frames.pop() || "";

    for (const frame of frames) {
      const line = frame.trim();
      if (!line.startsWith("data:")) continue;

      const jsonStr = line.slice(5).trim();
      if (!jsonStr) continue;

      let payload;
      try {
        payload = JSON.parse(jsonStr);
      } catch {
        continue;
      }

      if (payload.token) onToken?.(payload.token);
      if (payload.jobs) onJobs?.(payload.jobs, payload.count, payload.page_size);
      if (payload.saved_job) onSavedJob?.(payload.saved_job);
      if (payload.approval) onApproval?.(payload.approval);
      if (payload.error) onError?.(payload.error);
      if (payload.done) finish();
    }
  }

  finish(); // the connection closed without a "done" frame
}

async function postChat(path, body, token, handlers) {
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: authHeaders(token, { "Content-Type": "application/json" }),
      body: JSON.stringify(body),
    });
    await readChatStream(res, handlers);
  } catch (err) {
    handlers.onError?.(err.message || "Something went wrong while streaming the response.");
    handlers.onDone?.();
  }
}

/**
 * Uploads a file to attach to a chat message. The server extracts its text and
 * returns { filename, text, chars, truncated } - nothing is saved. Pass the
 * result back in streamChat's `attachments` so the model can read the file.
 */
export async function uploadChatAttachment(token, file) {
  const formData = new FormData();
  formData.append("file", file);

  const res = await fetch(`${API_BASE}/chat/attachments`, {
    method: "POST",
    // No Content-Type - the browser sets the multipart boundary itself.
    headers: authHeaders(token),
    body: formData,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || "Could not read that file.");
  }
  return res.json();
}

/**
 * Sends a user message and streams the reply.
 * attachments: [{ filename, text, truncated }] from uploadChatAttachment.
 */
export async function streamChat({ token, message, threadId, model, attachments, ...handlers }) {
  await postChat(
    "/chat/stream",
    { message, thread_id: threadId, model, attachments: attachments?.length ? attachments : undefined },
    token,
    handlers
  );
}

/**
 * Answers an approval card and streams the rest of the paused run.
 * decision: { action: "approve" | "edit" | "reject", to, subject, body }
 * ("to" is echoed back only so the server can detect a changed address; the
 * recipient itself can't be edited - it is always the user's own confirmed one.)
 */
export async function resumeChat({ token, threadId, decision, ...handlers }) {
  await postChat("/chat/resume", { thread_id: threadId, decision }, token, handlers);
}

/**
 * The approval (if any) a conversation is currently paused on - lets the card
 * come back after a reload or when reopening a conversation.
 * Returns { to, subject, body } or null.
 */
export async function fetchPendingApproval(token, threadId) {
  const res = await fetch(`${API_BASE}/chat/pending/${encodeURIComponent(threadId)}`, {
    headers: authHeaders(token),
  });
  if (!res.ok) return null;
  const data = await res.json().catch(() => ({}));
  return data.pending || null;
}