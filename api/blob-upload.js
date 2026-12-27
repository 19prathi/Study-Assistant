import crypto from "node:crypto";
import path from "node:path";
import {
  issueSignedToken,
  parseStoreIdFromDelegationToken,
  presignUrl,
} from "@vercel/blob";

const MAX_PDF_BYTES = 10 * 1024 * 1024;
const ALLOWED_TYPES = new Set(["notes", "paper"]);

function sanitizeFilename(rawName) {
  const base = path.posix.basename(String(rawName || "").replace(/\\/g, "/")).trim();
  const cleaned = base.replace(/[^\w.\- ()]/g, "_");
  return cleaned || "document.pdf";
}

export default async function handler(req, res) {
  if (req.method !== "POST") {
    return res.status(405).json({ error: "Method not allowed." });
  }

  let body = req.body;
  if (typeof body === "string") {
    try {
      body = JSON.parse(body);
    } catch {
      return res.status(400).json({ error: "Invalid JSON payload." });
    }
  }
  body = body || {};

  const filename = sanitizeFilename(body.filename);
  const docType = String(body.type || "notes").trim().toLowerCase();
  const size = Number(body.size || 0);

  if (!ALLOWED_TYPES.has(docType)) {
    return res.status(400).json({ error: "Document type must be 'notes' or 'paper'." });
  }
  if (!filename.toLowerCase().endsWith(".pdf")) {
    return res.status(400).json({ error: "Only PDF files are allowed." });
  }
  if (!Number.isFinite(size) || size <= 0) {
    return res.status(400).json({ error: "The uploaded PDF file is empty." });
  }
  if (size > MAX_PDF_BYTES) {
    return res.status(400).json({ error: "PDF file exceeds the 10 MB size limit." });
  }

  const docId = crypto.randomBytes(6).toString("hex");
  const pathname = `pdfs/${docId}/${filename}`;
  const validUntil = Date.now() + 5 * 60 * 1000;
  const oidcHeader = req.headers["x-vercel-oidc-token"];
  const oidcToken = typeof oidcHeader === "string" && oidcHeader.trim() ? oidcHeader.trim() : undefined;

  try {
    const signedToken = await issueSignedToken({
      pathname,
      operations: ["put"],
      validUntil,
      allowedContentTypes: ["application/pdf"],
      maximumSizeInBytes: MAX_PDF_BYTES,
      ...(oidcToken ? { oidcToken } : {}),
    });

    const { presignedUrl } = await presignUrl(signedToken, {
      operation: "put",
      pathname,
      access: "private",
      validUntil,
      allowedContentTypes: ["application/pdf"],
      maximumSizeInBytes: MAX_PDF_BYTES,
      allowOverwrite: false,
      addRandomSuffix: false,
    });

    const storeId = parseStoreIdFromDelegationToken(signedToken.delegationToken);

    return res.status(200).json({
      doc_id: docId,
      filename,
      type: docType,
      pathname,
      presigned_url: presignedUrl,
      headers: {
        "x-vercel-blob-store-id": storeId,
        "x-api-version": "13",
        "x-vercel-blob-access": "private",
        "x-content-type": "application/pdf",
      },
    });
  } catch (err) {
    const msg = err && err.message ? err.message : "Failed to prepare direct Blob upload.";
    const isAuth = /credential|token|forbidden|unauthorized|oidc/i.test(msg);
    return res.status(isAuth ? 503 : 502).json({ error: msg });
  }
}
