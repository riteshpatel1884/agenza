"use client";

import Report from "@/components/Report";
import SearchForm from "@/components/SearchForm";
import StepList from "@/components/StepList";
import { useResearch } from "@/hooks/useResearch";

function StatusLine({ status, elapsed }) {
  if (status === "running") {
    return (
      <div className="status" aria-live="polite">
        <span className="spinner" />
        <span>Working… {elapsed}s</span>
      </div>
    );
  }
  const text = {
    done: `Finished in ${elapsed}s`,
    stopped: "Stopped.",
    error: "Stopped because of an error.",
  }[status];
  return <div className="status">{text}</div>;
}

export default function Home() {
  const { status, steps, report, error, elapsed, question, start, stop } = useResearch();

  return (
    <main className="container">
      <h1>Research Agent</h1>
      <p className="sub">Ask a broad question. The agent plans, searches the web, and writes a cited report.</p>

      <SearchForm running={status === "running"} onSubmit={start} onStop={stop} />

      <StatusLine status={status} elapsed={elapsed} />
      <StepList steps={steps} />
      {error && (
        <div className="error" role="alert">
          {error}
        </div>
      )}
      {report && <Report markdown={report} question={question} />}
    </main>
  );
}