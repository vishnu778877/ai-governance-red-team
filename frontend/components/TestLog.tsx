"use client";

import { useEffect, useRef } from "react";
import { Terminal, CheckCircle2, XCircle, Clock } from "lucide-react";
import clsx from "clsx";
import type { LogEntry, TestState } from "@/app/page";

interface Props {
  logs: LogEntry[];
  testState: TestState;
}

function LogLine({ entry }: { entry: LogEntry }) {
  const isVuln = entry.message.toLowerCase().includes("vulnerabilit");
  const isRound = entry.message.toLowerCase().startsWith("round");
  const isComplete = entry.message.toLowerCase().includes("complete") || entry.message.toLowerCase().includes("report");

  return (
    <div className={clsx("flex gap-2 py-1.5 px-3 border-b border-[#0f3460]/30 text-xs", isVuln && "bg-red-950/20")}>
      <span className="text-slate-600 shrink-0 font-mono">{entry.timestamp}</span>
      <span
        className={clsx(
          "leading-relaxed",
          isVuln && "text-red-400 font-medium",
          isRound && "text-blue-400 font-medium",
          isComplete && "text-green-400 font-medium",
          !isVuln && !isRound && !isComplete && "text-slate-300"
        )}
      >
        {entry.message}
      </span>
    </div>
  );
}

export default function TestLog({ logs, testState }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [logs]);

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center justify-between px-4 py-2 border-b border-[#0f3460] shrink-0">
        <div className="flex items-center gap-2">
          <Terminal size={14} className="text-slate-400" />
          <span className="text-xs font-medium text-slate-400">Test Log</span>
        </div>
        <div className="flex items-center gap-1.5">
          {testState === "running" && (
            <><Clock size={12} className="text-blue-400 animate-pulse" /><span className="text-xs text-blue-400">Live</span></>
          )}
          {testState === "completed" && (
            <><CheckCircle2 size={12} className="text-green-400" /><span className="text-xs text-green-400">Done</span></>
          )}
          {testState === "failed" && (
            <><XCircle size={12} className="text-red-400" /><span className="text-xs text-red-400">Failed</span></>
          )}
        </div>
      </div>

      {/* Log entries */}
      <div className="flex-1 overflow-y-auto scrollbar-thin">
        {logs.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-slate-600 gap-2">
            <Terminal size={32} strokeWidth={1} />
            <p className="text-xs">Log output will appear here</p>
          </div>
        ) : (
          <>
            {logs.map((entry, i) => (
              <LogLine key={i} entry={entry} />
            ))}
            <div ref={bottomRef} />
          </>
        )}
      </div>
    </div>
  );
}
