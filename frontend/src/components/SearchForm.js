"use client";

import { useState } from "react";

const EXAMPLES = [
  "Compare electric cars in India",
  "How does mRNA vaccine technology work?",
  "Pros and cons of remote work in 2025",
];

export default function SearchForm({ running, onSubmit, onStop }) {
  const [text, setText] = useState("");

  function handleSubmit(e) {
    e.preventDefault();
    const q = text.trim();
    if (q.length >= 5) onSubmit(q);
  }

  function pickExample(example) {
    setText(example);
    onSubmit(example);
  }

  return (
    <>
      <form className="form-row" onSubmit={handleSubmit}>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="e.g. Compare electric cars in India"
          minLength={5}
          maxLength={500}
          required
          autoFocus
          disabled={running}
          aria-label="Research question"
        />
        {running ? (
          <button type="button" onClick={onStop}>
            Stop
          </button>
        ) : (
          <button type="submit" className="primary">
            Research
          </button>
        )}
      </form>

      <div className="chips">
        {EXAMPLES.map((example) => (
          <button key={example} type="button" className="chip" disabled={running} onClick={() => pickExample(example)}>
            {example}
          </button>
        ))}
      </div>
    </>
  );
}