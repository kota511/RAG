import { createContext, useContext } from "react";
import { api } from "./api";
import type { ChunkDetail, DocumentSummary, Module, ProgressItem } from "./types";

export interface PdfTarget {
  documentId: string;
  page: number;
  quote: string;
}

/** What every panel needs: the user's sources and their progress, a way to reload them, and the PDF viewer. */
export interface Library {
  documents: DocumentSummary[];
  progress: ProgressItem[];  // only sources with quiz answers
  dueCount: number | null;  // null until the count is known
  /** Loads the sources, progress, due count and today's AI usage again (after any change). Gives the sources, or nothing if they failed to load. */
  reload: () => Promise<DocumentSummary[] | undefined>;
  /** Loads the progress and the due count again; fails if /progress fails (reload hides that). */
  loadProgress: () => Promise<void>;
  openPdf: (target: PdfTarget) => void;
}

/** The modules (sorted by name) and the active one; null: all modules. */
export interface Modules {
  modules: Module[];
  moduleId: string | null;
  setModuleId: (id: string | null) => void;
}

export const ModulesContext = createContext<Modules>({ modules: [], moduleId: null, setModuleId: () => {} });
export const useModules = () => useContext(ModulesContext);

/** The sources the active module limits the page to (all sources when none is active). */
export const inModule = (documents: DocumentSummary[], moduleId: string | null) =>
  moduleId ? documents.filter((doc) => doc.module_id === moduleId) : documents;

/** The query string part that limits a request to the active module. */
export const moduleQuery = (moduleId: string | null, first = false) =>
  moduleId ? `${first ? "?" : "&"}module_id=${encodeURIComponent(moduleId)}` : "";

export const LibraryContext = createContext<Library | null>(null);

export function useLibrary(): Library {
  const library = useContext(LibraryContext);
  if (!library) throw new Error("useLibrary needs a LibraryContext provider");
  return library;
}

export function documentName(documents: DocumentSummary[], documentId: string): string {
  const doc = documents.find((item) => item.document_id === documentId);
  return doc?.filename || (doc ? doc.document_id : "Source");
}

// A chunk's text and page never change, so each is fetched once per page load.
const chunkRequests = new Map<string, Promise<ChunkDetail>>();
export function chunkInfo(chunkId: string): Promise<ChunkDetail> {
  let request = chunkRequests.get(chunkId);
  if (!request) {
    request = api<ChunkDetail>("GET", `/chunks/${encodeURIComponent(chunkId)}`);
    request.catch(() => chunkRequests.delete(chunkId));
    chunkRequests.set(chunkId, request);
  }
  return request;
}

/** Forgets the fetched chunks, so a new app start (or a new user) fetches them again. */
export const forgetChunks = () => chunkRequests.clear();
