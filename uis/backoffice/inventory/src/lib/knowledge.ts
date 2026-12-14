/**
 * Company knowledge base client (task 20, RAG): POST /knowledge/query of services/api/app/routes/knowledge.py,
 * over the shared authenticated HTTP client (./http.ts).
 */
import { createApiClient, type ApiClientOptions } from './http.js';

/** Same bounds as KnowledgeQuery in services/api/app/routes/knowledge.py. */
export const QUESTION_MIN = 3;
export const QUESTION_MAX = 1000;

export interface KnowledgeAnswer { answer: string }

export interface KnowledgeApi {
  ask(question: string): Promise<KnowledgeAnswer>;
}

export function createKnowledgeApi(options: ApiClientOptions): KnowledgeApi {
  const { request } = createApiClient(options);
  return { ask: question => request<KnowledgeAnswer>('POST', '/knowledge/query', { question }) };
}
