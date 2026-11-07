"use client";

import { useCallback, useMemo, useRef, useState } from "react";
import { fetchSavedJobs, saveJob, deleteSavedJob, computeJobId } from "../lib/api";

/**
 * Bookmarked listings, shown from the header (SavedJobsModal) and as the
 * bookmark icon on every JobCard.
 *
 * `savedJobIds` is a Set of job_id strings (see computeJobId in lib/api.js) so a
 * page of results can do an O(1) "is this one saved?" check per card.
 *
 * Changes are optimistic: the icon flips instantly and rolls back (with an
 * error message) if the request fails.
 */
export default function useSavedJobs({ getToken, setErrorMsg }) {
  const [savedJobs, setSavedJobs] = useState([]);
  const [loaded, setLoaded] = useState(false);

  const getTokenRef = useRef(getToken);
  getTokenRef.current = getToken;
  const savedRef = useRef(savedJobs);
  savedRef.current = savedJobs;

  const savedJobIds = useMemo(() => new Set(savedJobs.map((j) => j.job_id)), [savedJobs]);

  const refreshSavedJobs = useCallback(async () => {
    try {
      const token = await getTokenRef.current();
      const data = await fetchSavedJobs(token);
      setSavedJobs(data.jobs || []);
    } catch {
      // Non-fatal - the list just stays stale until the next refresh.
    } finally {
      setLoaded(true);
    }
  }, []);

  // Toggle from a JobCard / JobDetailsModal bookmark button.
  const toggleSaveJob = useCallback(
    async (job) => {
      const jobId = computeJobId(job);
      const previous = savedRef.current;
      const alreadySaved = previous.some((j) => j.job_id === jobId);

      if (alreadySaved) {
        setSavedJobs((prev) => prev.filter((j) => j.job_id !== jobId));
      } else {
        setSavedJobs((prev) => [{ ...job, job_id: jobId, saved_at: new Date().toISOString() }, ...prev]);
      }

      try {
        const token = await getTokenRef.current();
        if (alreadySaved) await deleteSavedJob(token, jobId);
        else await saveJob(token, job);
      } catch {
        setSavedJobs(previous);
        setErrorMsg(alreadySaved ? "Could not remove that saved job." : "Could not save that job.");
      }
    },
    [setErrorMsg]
  );

  // "Remove by id" for SavedJobsModal, which only has the saved row (job_id + a
  // copy of the listing), not a live job object from a fresh search.
  const removeSavedJob = useCallback(
    async (jobId) => {
      const previous = savedRef.current;
      setSavedJobs((prev) => prev.filter((j) => j.job_id !== jobId));
      try {
        const token = await getTokenRef.current();
        await deleteSavedJob(token, jobId);
      } catch {
        setSavedJobs(previous);
        setErrorMsg("Could not remove that saved job.");
      }
    },
    [setErrorMsg]
  );

  // The assistant saved a job in chat (the server already stored it): just
  // reflect it locally so the bookmark icon flips without a reload.
  const markSaved = useCallback((job) => {
    if (!job?.job_id) return;
    setSavedJobs((prev) =>
      prev.some((j) => j.job_id === job.job_id) ? prev : [{ ...job, saved_at: new Date().toISOString() }, ...prev]
    );
  }, []);

  return { savedJobs, savedJobIds, loaded, refreshSavedJobs, toggleSaveJob, removeSavedJob, markSaved };
}