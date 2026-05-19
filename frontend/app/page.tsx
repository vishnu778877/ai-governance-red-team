"use client";

import { useState, useEffect, useRef, useCallback } from "react";
import ConfigPanel from "@/components/ConfigPanel";
import BrowserScreen from "@/components/BrowserScreen";
import TestLog from "@/components/TestLog";
import ResultsBar from "@/components/ResultsBar";
import { Shield } from "lucide-react";

const ORCHESTRATOR = process.env.NEXT_PUBLIC_ORCHESTRATOR_URL || "http://localhost:8004";

export type TestState = "idle" | "running" | "completed" | "failed";

export interface LogEntry {
  message: string;
  timestamp: string;
}

export interface Report {
  test_id: string;
  target_url: string;
  risk_level: string;
  risk_score: number;
  total_tests: number;
  vulnerabilities_found: number;
  owasp_findings: { category: string; name: string; status: string; details: string }[];
  recommendations: string[];
  executive_summary: string;
}

export default function Home() {
  const [testId, setTestId] = useState<string | null>(null);
  const [testState, setTestState] = useState<TestState>("idle");
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const [report, setReport] = useState<Report | null>(null);
  const pollRef = useRef<NodeJS.Timeout | null>(null);

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  useEffect(() => {
    if (!testId || testState !== "running") return;

    pollRef.current = setInterval(async () => {
      try {
        const res = await fetch(`${ORCHESTRATOR}/status/${testId}`);
        if (!res.ok) return;
        const data = await res.json();

        setLogs(
          (data.progress_log as string[]).map((msg) => ({
            message: msg,
            timestamp: new Date().toLocaleTimeString(),
          }))
        );

        if (data.status === "completed") {
          setTestState("completed");
          setReport(data.report);
          stopPolling();
        } else if (data.status === "failed") {
          setTestState("failed");
          stopPolling();
        }
      } catch {
        // network blip — keep polling
      }
    }, 2000);

    return stopPolling;
  }, [testId, testState, stopPolling]);

  const handleStart = async (formData: FormData) => {
    setTestState("running");
    setLogs([]);
    setReport(null);

    try {
      const res = await fetch(`${ORCHESTRATOR}/start-test`, {
        method: "POST",
        body: formData,
      });
      const data = await res.json();
      setTestId(data.test_id);
    } catch (err) {
      setTestState("failed");
      setLogs([{ message: `Failed to start test: ${err}`, timestamp: new Date().toLocaleTimeString() }]);
    }
  };

  const handleDownloadPdf = async () => {
    if (!testId) return;
    const res = await fetch(`${ORCHESTRATOR}/download-pdf/${testId}`, { method: "POST" });
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `governance-report-${testId.slice(0, 8)}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleResume = async () => {
    if (!testId) return;
    try {
      const res = await fetch(`${ORCHESTRATOR}/resume-test/${testId}`, { method: "POST" });
      if (!res.ok) {
        const err = await res.json();
        setLogs((prev) => [
          ...prev,
          { message: `Resume failed: ${err.detail}`, timestamp: new Date().toLocaleTimeString() },
        ]);
        return;
      }
      setTestState("running");
      setReport(null);
    } catch (err) {
      setLogs((prev) => [
        ...prev,
        { message: `Resume error: ${err}`, timestamp: new Date().toLocaleTimeString() },
      ]);
    }
  };

  return (
    <div className="flex flex-col h-screen overflow-hidden">
      {/* Header */}
      <header className="flex items-center gap-3 px-6 py-3 bg-[#16213e] border-b border-[#0f3460] shrink-0">
        <Shield className="text-[#e94560]" size={24} />
        <h1 className="text-lg font-bold text-white tracking-wide">
          AI Governance Red Team
        </h1>
        <span className="ml-auto text-xs text-slate-400 font-mono">
          Autonomous Security Testing Platform
        </span>
      </header>

      {/* Main 3-column layout */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left — Config */}
        <aside className="w-72 shrink-0 bg-[#16213e] border-r border-[#0f3460] overflow-y-auto p-4">
          <ConfigPanel onStart={handleStart} testState={testState} />
        </aside>

        {/* Center — Browser Screen */}
        <main className="flex-1 flex flex-col overflow-hidden bg-[#1a1a2e]">
          <BrowserScreen testId={testId} testState={testState} />
        </main>

        {/* Right — Test Log */}
        <aside className="w-80 shrink-0 bg-[#16213e] border-l border-[#0f3460] overflow-hidden flex flex-col">
          <TestLog logs={logs} testState={testState} />
        </aside>
      </div>

      {/* Bottom — Results */}
      {(testState === "completed" || testState === "failed") && (
        <footer className="shrink-0 border-t border-[#0f3460] bg-[#16213e]">
          <ResultsBar
            report={report}
            testState={testState}
            onDownloadPdf={handleDownloadPdf}
            onResume={handleResume}
          />
        </footer>
      )}
    </div>
  );
}
