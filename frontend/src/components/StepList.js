const LABELS = {
  planner: "Planning",
  researcher: "Researching",
  writer: "Writing",
  critic: "Reviewing",
};

export default function StepList({ steps }) {
  return (
    <ol className="steps" aria-live="polite">
      {steps.map((step, i) => (
        <li key={i}>
          <span className="badge">{LABELS[step.node] || step.node}</span>
          <span className="detail">{step.detail}</span>
        </li>
      ))}
    </ol>
  );
}