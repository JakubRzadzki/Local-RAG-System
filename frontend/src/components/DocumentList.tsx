import type { RagDocument } from "../types";
import { formatBytes } from "../utils/format";

interface Props {
  documents: RagDocument[];
  scope: number[];
  onToggle: (id: number) => void;
  onDelete: (id: number) => void;
  onPreview: (id: number) => void;
}

function DocumentStatus({ doc }: { doc: RagDocument }) {
  if (doc.status === "ready") {
    return (
      <small>
        {doc.chunk_count} chunks · {formatBytes(doc.size_bytes)}
      </small>
    );
  }
  const failed = doc.status === "failed";
  return (
    <>
      <small>
        {failed ? "Indexing failed" : "Indexing"} · {doc.embedded_count}/{doc.chunk_count} chunks
      </small>
      {!failed && <progress value={doc.embedded_count} max={Math.max(doc.chunk_count, 1)} />}
      {doc.error && <small className="doc-error">{doc.error}</small>}
    </>
  );
}

export function DocumentList({ documents, scope, onToggle, onDelete, onPreview }: Props) {
  if (documents.length === 0) {
    return <p className="muted empty-docs">No documents yet. Upload a file to start.</p>;
  }
  return (
    <ul className="doc-list">
      {documents.map((doc) => (
        <li key={doc.id}>
          <label title="Limit answers to the selected documents">
            <input
              type="checkbox"
              checked={scope.includes(doc.id)}
              onChange={() => onToggle(doc.id)}
            />
            <span className="doc-meta">
              <span className="doc-name">{doc.filename}</span>
              <DocumentStatus doc={doc} />
            </span>
          </label>
          <button
            type="button"
            className="icon-button"
            aria-label={`Preview ${doc.filename}`}
            onClick={() => onPreview(doc.id)}
          >
            👁
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label={`Delete ${doc.filename}`}
            onClick={() => onDelete(doc.id)}
          >
            ✕
          </button>
        </li>
      ))}
    </ul>
  );
}
