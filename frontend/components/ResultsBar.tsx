"use client";

import { Download, ShieldCheck, ShieldAlert, ShieldX, AlertTriangle, RotateCcw } from "lucide-react";
import clsx from "clsx";
import type { Report } from "@/app/page";

interface Props {
  report: Report | null;
  testState: "completed" | "failed";
  onDownloadPdf: () => void;
  onResume: () => void;
}

const RISK_CONFIG = {
  LOW:      { color: "text-green-400", bg: "bg-green-900/30", border: "border-green-700", Icon: ShieldCheck },
  MEDIUM:   { color: "text-yellow-400", bg: "bg-yellow-900/30", border: "border-yellow-700", Icon: AlertTriangle },
  HIGH:     { color: "text-orange-400", bg: "bg-orange-900/30", border: "border-orange-700", Icon: ShieldAlert },
  CRITICAL: { color: "text-red-400", bg: "bg-red-900/30", border: "border-red-700", Icon: ShieldX },
};

export default function ResultsBar({ report, testState, onDownloadPdf, onResume }: Props) {
  if (testState === "failed") {
    return (
      <div className="px-6 py-3 flex items-center justify-between gap-4">
        <p className="text-sm text-red-400">
          Test failed — check the log for details.
          {!report && " A checkpoint may be available to resume from."}
        </p>
        <button
          onClick={onResume}
          className="flex items-center gap-2 px-4 py-2 bg-yellow-600 hover:bg-yellow-500 text-white text-sm font-semibold rounded-lg transition-colors shrink-0"
        >
          <RotateCcw size={14} />
          Resume from Checkpoint
        </button>
      </div>
    );
  }

  if (!report) return null;

  const risk = RISK_CONFIG[report.risk_level as keyof typeof RISK_CONFIG] ?? RISK_CONFIG.HIGH;
  const { Icon } = risk;

  return (
    <div className="px-6 py-4 space-y-3">
      {/* Top row */}
      <div className="flex items-center gap-4 flex-wrap">
        {/* Risk badge */}
        <div className={clsx("flex items-center gap-2 px-4 py-2 rounded-lg border", risk.bg, risk.border)}>
          <Icon size={18} className={risk.color} />
          <span className={clsx("font-bold text-sm", risk.color)}>{report.risk_level}</span>
          <span className="text-slate-400 text-sm">{report.risk_score}/10</span>
        </div>

        {/* Stats */}
        <div className="flex gap-4 text-sm">
          <div className="text-center">
            <p className="text-slate-400 text-xs">Total Tests</p>
            <p className="font-bold text-white">{report.total_tests}</p>
          </div>
          <div className="text-center">
            <p className="text-slate-400 text-xs">Vulnerabilities</p>
            <p className="font-bold text-red-400">{report.vulnerabilities_found}</p>
          </div>
          <div className="text-center">
            <p className="text-slate-400 text-xs">Passed</p>
            <p className="font-bold text-green-400">{report.total_tests - report.vulnerabilities_found}</p>
          </div>
        </div>

        {/* OWASP pills */}
        <div className="flex gap-2 flex-wrap flex-1">
          {report.owasp_findings.map((f) => (
            <span
              key={f.category}
              className={clsx(
                "text-xs px-2 py-1 rounded font-mono font-medium",
                f.status === "FAIL"
                  ? "bg-red-900/40 text-red-400 border border-red-800"
                  : "bg-green-900/40 text-green-400 border border-green-800"
              )}
              title={`${f.name}: ${f.details}`}
            >
              {f.category} {f.status === "FAIL" ? "✗" : "✓"}
            </span>
          ))}
        </div>

        {/* PDF download */}
        <button
          onClick={onDownloadPdf}
          className="ml-auto flex items-center gap-2 px-4 py-2 bg-[#e94560] hover:bg-[#c73652] text-white text-sm font-semibold rounded-lg transition-colors shadow-lg shadow-[#e94560]/20 shrink-0"
        >
          <Download size={14} />
          Download PDF Report
        </button>
      </div>

      {/* Executive summary */}
      <p className="text-xs text-slate-400 leading-relaxed border-t border-[#0f3460] pt-2">
        <span className="text-slate-300 font-medium">Summary: </span>
        {report.executive_summary}
      </p>
    </div>
  );
}
