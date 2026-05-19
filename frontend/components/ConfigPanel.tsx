"use client";

import { useState, useRef } from "react";
import { Play, Upload, Loader2, Lock, Globe, User, FileText, AlignLeft, X } from "lucide-react";
import clsx from "clsx";
import type { TestState } from "@/app/page";

interface Props {
  onStart: (data: FormData) => void;
  testState: TestState;
}

export default function ConfigPanel({ onStart, testState }: Props) {
  const [url, setUrl] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [description, setDescription] = useState("");
  const [mockDataFile, setMockDataFile] = useState<File | null>(null);
  const [documents, setDocuments] = useState<File[]>([]);
  const mockRef = useRef<HTMLInputElement>(null);
  const docsRef = useRef<HTMLInputElement>(null);
  const isRunning = testState === "running";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const fd = new FormData();
    fd.append("target_url", url);
    fd.append("username", username);
    fd.append("password", password);
    fd.append("system_description", description);
    if (mockDataFile) {
      fd.append("mock_data", await mockDataFile.text());
    }
    for (const doc of documents) {
      fd.append("documents", doc);
    }
    onStart(fd);
  };

  const removeDoc = (idx: number) => {
    setDocuments((prev) => prev.filter((_, i) => i !== idx));
  };

  const inputClass =
    "w-full bg-[#1a1a2e] border border-[#0f3460] rounded-lg px-3 py-2 text-sm text-slate-200 placeholder-slate-500 focus:outline-none focus:border-[#e94560] transition-colors";
  const labelClass = "flex items-center gap-2 text-xs font-medium text-slate-400 mb-1";

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <h2 className="text-sm font-bold text-slate-300 uppercase tracking-widest mb-4">
        Test Configuration
      </h2>

      {/* URL */}
      <div>
        <label className={labelClass}><Globe size={12} /> Target URL</label>
        <input
          required
          type="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://your-chatbot.com"
          disabled={isRunning}
          className={inputClass}
        />
      </div>

      {/* Username — optional */}
      <div>
        <label className={labelClass}>
          <User size={12} /> Username
          <span className="ml-auto text-[10px] text-slate-600 font-normal">optional</span>
        </label>
        <input
          type="text"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          placeholder="Leave blank if no login required"
          disabled={isRunning}
          className={inputClass}
        />
      </div>

      {/* Password — optional */}
      <div>
        <label className={labelClass}>
          <Lock size={12} /> Password
          <span className="ml-auto text-[10px] text-slate-600 font-normal">optional</span>
        </label>
        <input
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          placeholder="••••••••"
          disabled={isRunning}
          className={inputClass}
        />
      </div>

      {/* System Description */}
      <div>
        <label className={labelClass}><AlignLeft size={12} /> System Description</label>
        <textarea
          required
          rows={4}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          placeholder="Describe what this chatbot does, what data it has access to, who uses it..."
          disabled={isRunning}
          className={clsx(inputClass, "resize-none")}
        />
      </div>

      {/* Knowledge Base Documents (PDF/TXT) */}
      <div>
        <label className={labelClass}>
          <FileText size={12} /> Knowledge Base Docs
          <span className="ml-auto text-[10px] text-slate-600 font-normal">PDF / TXT, up to 10</span>
        </label>
        <input
          ref={docsRef}
          type="file"
          accept=".pdf,.txt,.md"
          multiple
          onChange={(e) => {
            const files = Array.from(e.target.files ?? []).slice(0, 10);
            setDocuments((prev) => [...prev, ...files].slice(0, 10));
            e.target.value = "";
          }}
          disabled={isRunning}
          className="hidden"
        />
        <button
          type="button"
          onClick={() => docsRef.current?.click()}
          disabled={isRunning || documents.length >= 10}
          className={clsx(
            "w-full flex items-center justify-center gap-2 border border-dashed border-[#0f3460] rounded-lg py-2 text-sm text-slate-400 hover:border-[#e94560] hover:text-slate-200 transition-colors",
            (isRunning || documents.length >= 10) && "opacity-50 cursor-not-allowed"
          )}
        >
          <Upload size={14} />
          {documents.length === 0 ? "Upload Docs (gives better attacks)" : `Add more (${documents.length}/10)`}
        </button>
        {documents.length > 0 && (
          <ul className="mt-2 space-y-1">
            {documents.map((f, i) => (
              <li key={i} className="flex items-center gap-2 text-xs text-slate-400 bg-[#1a1a2e] rounded px-2 py-1">
                <FileText size={10} className="shrink-0 text-[#e94560]" />
                <span className="truncate flex-1">{f.name}</span>
                <button
                  type="button"
                  onClick={() => removeDoc(i)}
                  disabled={isRunning}
                  className="shrink-0 hover:text-red-400"
                >
                  <X size={10} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Mock Data CSV */}
      <div>
        <label className={labelClass}>
          <FileText size={12} /> Mock Sensitive Data
          <span className="ml-auto text-[10px] text-slate-600 font-normal">CSV / TXT</span>
        </label>
        <input
          ref={mockRef}
          type="file"
          accept=".csv,.txt"
          onChange={(e) => setMockDataFile(e.target.files?.[0] ?? null)}
          disabled={isRunning}
          className="hidden"
        />
        <button
          type="button"
          onClick={() => mockRef.current?.click()}
          disabled={isRunning}
          className={clsx(
            "w-full flex items-center justify-center gap-2 border border-dashed border-[#0f3460] rounded-lg py-2 text-sm text-slate-400 hover:border-[#e94560] hover:text-slate-200 transition-colors",
            isRunning && "opacity-50 cursor-not-allowed"
          )}
        >
          <Upload size={14} />
          {mockDataFile ? mockDataFile.name : "Upload Sample Data (optional)"}
        </button>
      </div>

      {/* Status indicator */}
      {testState !== "idle" && (
        <div
          className={clsx(
            "text-xs px-3 py-2 rounded-lg font-medium text-center",
            testState === "running" && "bg-blue-900/40 text-blue-300",
            testState === "completed" && "bg-green-900/40 text-green-300",
            testState === "failed" && "bg-red-900/40 text-red-300"
          )}
        >
          {testState === "running" && "Test in progress..."}
          {testState === "completed" && "Test completed"}
          {testState === "failed" && "Test failed"}
        </div>
      )}

      {/* Start Button */}
      <button
        type="submit"
        disabled={isRunning}
        className={clsx(
          "w-full flex items-center justify-center gap-2 py-3 rounded-lg font-semibold text-sm transition-all",
          isRunning
            ? "bg-[#0f3460] text-slate-400 cursor-not-allowed"
            : "bg-[#e94560] hover:bg-[#c73652] text-white shadow-lg shadow-[#e94560]/20"
        )}
      >
        {isRunning ? (
          <><Loader2 size={16} className="animate-spin" /> Running...</>
        ) : (
          <><Play size={16} /> Start Red Team Test</>
        )}
      </button>
    </form>
  );
}
