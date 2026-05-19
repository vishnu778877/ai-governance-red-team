"use client";

import { useEffect, useState, useRef } from "react";
import { Monitor, Wifi, WifiOff } from "lucide-react";
import type { TestState } from "@/app/page";

const ORCHESTRATOR = process.env.NEXT_PUBLIC_ORCHESTRATOR_URL || "http://localhost:8004";

interface Props {
  testId: string | null;
  testState: TestState;
}

export default function BrowserScreen({ testId, testState }: Props) {
  const [screenshotUrl, setScreenshotUrl] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);
  const intervalRef = useRef<NodeJS.Timeout | null>(null);

  useEffect(() => {
    if (!testId || testState !== "running") {
      if (intervalRef.current) clearInterval(intervalRef.current);
      return;
    }

    const fetchScreenshot = async () => {
      try {
        const res = await fetch(`${ORCHESTRATOR}/screenshot/${testId}`, { cache: "no-store" });
        if (res.ok) {
          const blob = await res.blob();
          const url = URL.createObjectURL(blob);
          setScreenshotUrl((prev) => {
            if (prev) URL.revokeObjectURL(prev);
            return url;
          });
          setConnected(true);
        }
      } catch {
        setConnected(false);
      }
    };

    intervalRef.current = setInterval(fetchScreenshot, 1500);
    return () => {
      if (intervalRef.current) clearInterval(intervalRef.current);
    };
  }, [testId, testState]);

  return (
    <div className="flex flex-col h-full">
      {/* Screen header */}
      <div className="flex items-center justify-between px-4 py-2 bg-[#16213e] border-b border-[#0f3460] shrink-0">
        <div className="flex items-center gap-2">
          <Monitor size={14} className="text-slate-400" />
          <span className="text-xs font-medium text-slate-400">Live Browser</span>
        </div>
        <div className="flex items-center gap-1.5">
          {connected ? (
            <><Wifi size={12} className="text-green-400" /><span className="text-xs text-green-400">Live</span></>
          ) : (
            <><WifiOff size={12} className="text-slate-500" /><span className="text-xs text-slate-500">Waiting</span></>
          )}
        </div>
      </div>

      {/* Screen body */}
      <div className="flex-1 flex items-center justify-center overflow-hidden bg-[#0d0d1a] relative">
        {screenshotUrl ? (
          <img
            src={screenshotUrl}
            alt="Live browser view"
            className="max-w-full max-h-full object-contain"
          />
        ) : (
          <div className="flex flex-col items-center gap-4 text-slate-600">
            <Monitor size={64} strokeWidth={1} />
            <p className="text-sm">
              {testState === "idle"
                ? "Configure and start a test to see the browser"
                : "Waiting for browser session..."}
            </p>
            {testState === "running" && (
              <div className="flex gap-1">
                {[0, 1, 2].map((i) => (
                  <div
                    key={i}
                    className="w-2 h-2 rounded-full bg-[#e94560] animate-bounce"
                    style={{ animationDelay: `${i * 0.15}s` }}
                  />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
