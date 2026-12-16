import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "MCP-Guard | Policy & Audit Trace Viewer",
  description: "Real-time audit log and policy enforcement viewer for MCP-Guard",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
