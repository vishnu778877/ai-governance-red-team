import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI Governance Red Team",
  description: "Autonomous AI chatbot security testing platform",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-[#1a1a2e]">{children}</body>
    </html>
  );
}
