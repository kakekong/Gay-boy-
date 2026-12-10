import { useEffect, useState } from "react";
import { X, Download, Loader2, AlertCircle, ExternalLink } from "lucide-react";
import { api } from "@/api/client";
import { T } from "@/store/lang";

interface Props {
  attachmentId: string;
  filename: string;
  contentType: string | null;
  onClose: () => void;
}

// Infer a MIME type from the filename when the stored content_type is
// missing or generic — same logic used by AttachmentsSection so previews
// don't fall over on octet-stream uploads.
function inferMime(filename: string, declared: string | null): string {
  const d = (declared || "").toLowerCase();
  if (d && d !== "application/octet-stream") return d;
  const ext = (filename.split(".").pop() || "").toLowerCase();
  const map: Record<string, string> = {
    pdf:  "application/pdf",
    png:  "image/png",  jpg: "image/jpeg", jpeg: "image/jpeg",
    gif:  "image/gif",  webp: "image/webp", svg: "image/svg+xml", bmp: "image/bmp",
    mp4:  "video/mp4",  webm: "video/webm", mov: "video/quicktime",
    mp3:  "audio/mpeg", wav: "audio/wav",
    txt:  "text/plain", csv: "text/csv", html: "text/html", json: "application/json",
  };
  return map[ext] || d || "application/octet-stream";
}

// ─── What a file may be shown as ─────────────────────────────────────────────
// A blob URL made here belongs to the app's own address. A file that the
// browser treats as a page (HTML, XHTML, SVG, XML) and that is put in an
// iframe or opened in a tab runs its scripts AS THE APP — it can read the
// session out of browser storage. Anyone who can attach a file could plant
// one for the director to preview. So nothing here is ever rendered as a
// page: pictures go in an <img> (where SVG scripts never run), PDFs to the
// browser's PDF viewer, anything textual is read as text and printed by
// React, and everything else can only be downloaded.

type Kind = "image" | "svg" | "pdf" | "text" | "media" | "other";

const RASTER = /^image\/(png|jpe?g|pjpeg|gif|webp|bmp|avif|x-icon|vnd\.microsoft\.icon)$/;
const TEXT_EXT = /\.(txt|csv|tsv|log|md|json|xml|html?|xhtml|svg|js|mjs|css|ya?ml|ini)$/i;
const PAGE_EXT = /\.(html?|xhtml|xht|svg|svgz|xml|xsl|xslt|mht|mhtml|js|mjs)$/i;
const TEXT_PREVIEW_MAX = 1024 * 1024;

function kindOf(mime: string, filename: string): Kind {
  const m = mime.split(";")[0].trim().toLowerCase();
  if (m === "image/svg+xml") return "svg";
  // A page in disguise: whatever it claims to be, a file NAMED like a page is
  // only ever shown as text.
  if (PAGE_EXT.test(filename)) return "text";
  if (RASTER.test(m)) return "image";
  if (m === "application/pdf") return "pdf";
  if (m.startsWith("video/") || m.startsWith("audio/")) return "media";
  if (m.startsWith("text/") || m === "application/json" || m.endsWith("+xml")
      || m.endsWith("/xml") || m.includes("javascript") || m.includes("ecmascript")
      || TEXT_EXT.test(filename)) return "text";
  return "other";
}

/** The type the blob is minted with. Only types the browser can never run
 *  as a page keep their own; the rest become text or a plain download. */
function blobTypeFor(kind: Kind, mime: string): string {
  if (kind === "image" || kind === "pdf" || kind === "media" || kind === "svg") return mime;
  if (kind === "text") return "text/plain;charset=utf-8";
  return "application/octet-stream";
}

/**
 * In-SPA file preview. Renders inside a modal overlay so we
 * never have to open a new window — Safari blocks popups opened from async
 * XHR callbacks, which used to redirect the current tab to the blob URL
 * and dump the user back at the SPA's home route. This modal keeps the
 * user where they were and offers a download fallback for files the
 * browser can't render inline.
 */
export function FilePreviewModal({ attachmentId, filename, contentType, onClose }: Props) {
  const [blobUrl, setBlobUrl] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Best guess before the file arrives; the response's own Content-Type
  // refines it below, so callers that only know an id still get a real
  // preview instead of the "can't render this" fallback.
  const declaredMime = inferMime(filename, contentType);
  const [mime, setMime] = useState(declaredMime);
  const [text, setText] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);
  const kind = kindOf(mime, filename);
  // Opening the blob in its own tab is only offered for types that cannot
  // run as a page there.
  const tabSafe = kind === "image" || kind === "pdf" || kind === "media";

  useEffect(() => {
    let cancelled = false;
    let url: string | null = null;
    api.get(`/attachments/${attachmentId}/download`, {
      params: { inline: 1 },
      responseType: "blob",
    })
      .then((r) => {
        if (cancelled) return;
        // The API serves the stored content type. Trust it over our guess
        // unless it's the generic fallback, which tells us nothing.
        const served = String((r.data as Blob)?.type || "")
          .split(";")[0].trim().toLowerCase();
        const effective = served && served !== "application/octet-stream"
          ? served
          : declaredMime;
        setMime(effective);
        const k = kindOf(effective, filename);
        const blob = new Blob([r.data], { type: blobTypeFor(k, effective) });
        url = URL.createObjectURL(blob);
        setBlobUrl(url);
        if (k === "text") {
          setTruncated(blob.size > TEXT_PREVIEW_MAX);
          blob.slice(0, TEXT_PREVIEW_MAX).text()
            .then((s) => { if (!cancelled) setText(s); })
            .catch(() => { if (!cancelled) setText(""); });
        }
      })
      .catch((e) => {
        if (cancelled) return;
        const status = e?.response?.status;
        if (status === 410) {
          setErr("This file is missing from server storage. It was probably wiped by a restart — please re-upload.");
        } else {
          setErr(
            e?.response?.data?.detail
              ?? e?.message
              ?? "Couldn't load file"
          );
        }
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [attachmentId, declaredMime, filename]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  function download() {
    if (!blobUrl) return;
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  }

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-ink-900/70 backdrop-blur-sm">
      <header className="h-12 bg-white/95 border-b border-ink-200 flex items-center px-4 gap-3 shrink-0">
        <div className="font-medium text-sm truncate flex-1">{filename}</div>
        <div className="text-[10px] uppercase tracking-wider muted hidden sm:block">{mime}</div>
        <button
          onClick={download}
          disabled={!blobUrl}
          className="btn-ghost text-xs disabled:opacity-50"
          title={T("Download")}
        >
          <Download size={14} /> {T("Download")}</button>
        {blobUrl && tabSafe && (
          // Last-resort full-tab open, only after the user has clicked
          // (so the click is properly user-initiated and Safari allows it).
          <a
            href={blobUrl}
            target="_blank"
            rel="noopener"
            className="btn-ghost text-xs"
            title={T("Open in a new tab")}
          >
            <ExternalLink size={14} /> {T("New tab")}</a>
        )}
        <button onClick={onClose} className="btn-ghost" title={T("Close (Esc)")}>
          <X size={16} />
        </button>
      </header>

      <div className="flex-1 overflow-auto grid place-items-stretch p-2 sm:p-4">
        {err ? (
          <div className="self-center justify-self-center max-w-md bg-white rounded-2xl shadow-card p-6 text-center space-y-2">
            <AlertCircle size={28} className="mx-auto text-amber-500" />
            <div className="font-semibold">{T("Couldn't preview this file")}</div>
            <p className="text-sm text-ink-600">{err}</p>
          </div>
        ) : !blobUrl ? (
          <div className="self-center justify-self-center text-white flex items-center gap-2 text-sm">
            <Loader2 size={16} className="animate-spin" /> {T("Loading…")}</div>
        ) : kind === "image" || kind === "svg" ? (
          // An <img> never runs scripts, SVG included.
          <img
            src={blobUrl}
            alt={filename}
            className="self-center justify-self-center max-w-full max-h-full bg-white rounded-lg shadow-card"
          />
        ) : kind === "pdf" ? (
          <iframe
            src={blobUrl}
            title={filename}
            className="w-full h-full bg-white rounded-lg"
          />
        ) : kind === "text" ? (
          text === null ? (
            <div className="self-center justify-self-center text-white flex items-center gap-2 text-sm">
              <Loader2 size={16} className="animate-spin" /> {T("Loading…")}</div>
          ) : (
            // Printed by React as text — markup in the file shows as markup.
            <div className="w-full h-full bg-white rounded-lg overflow-auto">
              {truncated && (
                <div className="sticky top-0 bg-amber-50 border-b border-amber-200 px-4 py-1.5 text-xs text-amber-800">
                  {T("Showing the first 1 MB. Download the file to see all of it.")}
                </div>
              )}
              <pre className="p-4 text-xs leading-relaxed font-mono whitespace-pre-wrap break-words text-ink-800">{text}</pre>
            </div>
          )
        ) : (
          // Office docs, archives, video / audio with codec quirks — the
          // browser may not render inline. Give the user the controls to
          // get at the file without leaving the page.
          <div className="self-center justify-self-center max-w-md bg-white rounded-2xl shadow-card p-6 text-center space-y-3">
            <div className="font-semibold">{T("This file type can't be previewed")}</div>
            <p className="text-sm text-ink-600">
              {T("Your browser can't render")}{" "}<span className="font-mono">{mime}</span> {T("inline. Download it or open in a new tab instead.")}</p>
            <div className="flex justify-center gap-2 pt-1">
              <button className="btn-primary" onClick={download}>
                <Download size={14} /> {T("Download")}</button>
              {tabSafe && (
                <a
                  className="btn-ghost"
                  href={blobUrl}
                  target="_blank"
                  rel="noopener"
                >
                  <ExternalLink size={14} /> {T("New tab")}</a>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
