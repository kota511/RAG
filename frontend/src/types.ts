// The shapes the FastAPI server sends (see the response models in app/main.py).

export interface Account {
  email: string;
  name: string | null;
  picture: string | null;
  member_since: string;
  ai_requests_today: number;
  daily_ai_limit: number;
  sources: number;
  max_sources: number;
}

export interface DocumentSummary {
  document_id: string;
  filename: string | null;
  content_type: string | null;
  size_bytes: number;
  character_count: number;
  chunk_count: number;
  topics: string[];
  has_file: boolean;
  module_id?: string | null;
}

export interface Module {
  module_id: string;
  name: string;
  exam_date: string | null;
  document_count: number;
}

export interface Citation {
  document_id: string;
  chunk_id: string;
  chunk_index: number;
  text: string;
  score: number;
  page: number | null;
}

export interface Answer {
  answer: string;
  insufficient_context: boolean;
  citations: Citation[];
}

export interface ChatMessage extends Answer {
  question: string;
  asked_at: string;
}

export interface ChunkDetail {
  document_id: string;
  chunk_id: string;
  chunk_index: number;
  text: string;
  page: number | null;
  topic: string | null;
}

export type QuizMode = "spread" | "new" | "weak" | "deep" | "topic";
export type QuizDepth = "mixed" | "facts" | "why" | "apply" | "explain";

export interface QuizItem {
  question: string;
  chunk_id: string;
  document_id: string;
  quote?: string | null;
  key_points?: string[];
  page?: number | null;
  topic?: string | null;
  result?: QuizResult | null;
}

export type Score = 0 | 1 | 2;

export interface Grade {
  score: Score;
  feedback: string;
  missing_points: string[];
}

/** A saved answer of a stored quiz. */
export interface QuizResult extends Grade {
  answer: string;
  confidence?: Confidence | null;
}

/** How sure the student was: 1 guess, 2 fairly sure, 3 sure. */
export type Confidence = 1 | 2 | 3;

export interface CalibrationLevel {
  confidence: Confidence;
  count: number;
  correct: number;
  partly: number;
  wrong: number;
}

/** `GET /calibration`: results by confidence level, and the latest answers that were sure but wrong. */
export interface Calibration {
  levels: CalibrationLevel[];
  sure_but_wrong: { question: string; chunk_id: string; document_id: string; answer: string; attempted_at: string }[];
}

/** `GET /quiz/{id}`: a stored quiz, each question with its latest saved result. */
export interface StoredQuiz {
  quiz_id: string;
  created_at: string;
  document_ids: string[];
  questions: QuizItem[];
}

export interface ReviewItem {
  question: string;
  chunk_id: string;
  document_id: string;
  score: Score;
  answer: string;
  feedback: string;
  attempted_at: string;
  attempt_count: number;
  missing_points: string[];
  quote: string | null;
  key_points: string[];
  confidence?: Confidence | null;
}

export interface DueResponse {
  items: ReviewItem[];
  due_count: number;
  next_due_at: string | null;
}

export interface TopicProgress {
  title: string;
  chunk_count: number;
  covered_chunks: number;
  mastery: number;
}

export interface ProgressItem {
  document_id: string;
  filename: string | null;
  chunk_count: number;
  covered_chunks: number;
  coverage: number;
  mastery: number;
  questions_mastered: number;
  questions_to_review: number;
  weak_parts: number;
  topics: TopicProgress[];
}

export interface McpClient {
  client_id: string;
  client_name: string | null;
  connected_at: string;
}

export interface ReviewSettings {
  pace: "more" | "normal" | "less";
  partly_days: number;
  first_days: number;
  second_days: number;
  start_ease: number;
  max_days: number;
}

export interface ReviewSettingsReply {
  settings: ReviewSettings;
  defaults: ReviewSettings;
  limits: Record<Exclude<keyof ReviewSettings, "pace">, [number, number]>;
}
