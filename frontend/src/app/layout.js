import "./globals.css";

export const metadata = {
  title: "Research Agent",
  description: "Ask a broad question. The agent plans, searches the web, and writes a cited report.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}