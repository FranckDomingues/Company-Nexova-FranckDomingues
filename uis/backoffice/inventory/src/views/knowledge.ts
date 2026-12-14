import type { ViewContext } from '../context.js';
import { h, UI } from '../dom.js';
import { ApiError } from '../lib/http.js';
import { QUESTION_MAX, QUESTION_MIN } from '../lib/knowledge.js';
import { pageHeader } from './products.js';

/**
 * "Base de conocimiento" (task 20): SDRs and Marcos Ibáñez's sales team ask about Nexova's service lines,
 * pricing, SLA and objections; POST /knowledge/query answers only from the company documents, citing them.
 */

export const EXAMPLES = [
  '¿Cuánto cuesta el servicio de selección de personal?',
  '¿Cuál es la garantía de reposición si el candidato sale de la empresa?',
  'El cliente dice que una consultora local cobra menos, ¿qué le respondo?',
];

function errorText(error: unknown): string {
  if (error instanceof ApiError && error.status === 503) {
    return 'La base de conocimiento no está disponible en este momento. Inténtalo de nuevo en unos minutos.';
  }
  if (error instanceof ApiError && error.status === 422) {
    return `La pregunta debe tener entre ${QUESTION_MIN} y ${QUESTION_MAX} caracteres.`;
  }
  return `No se pudo obtener la respuesta: ${error instanceof Error ? error.message : String(error)}`;
}

export function renderKnowledge(ctx: ViewContext): void {
  const input = h('textarea', {
    id: 'knowledge-question', name: 'question', rows: 3, required: true, minLength: QUESTION_MIN, maxLength: QUESTION_MAX,
    className: `${UI.input} py-2`, placeholder: EXAMPLES[0], 'aria-describedby': 'knowledge-hint',
  }) as HTMLTextAreaElement;
  const submit = h('button', { type: 'submit', className: UI.primary }, 'Preguntar') as HTMLButtonElement;
  const result = h('div', { id: 'knowledge-result', 'aria-live': 'polite', className: 'mt-6' });
  const examples = EXAMPLES.map(text => {
    const button = h('button', { type: 'button', className: UI.secondary, dataset: { example: '' } }, text);
    button.addEventListener('click', () => { input.value = text; input.focus(); });
    return button;
  });
  const form = h('form', { id: 'knowledge-form', className: `mt-6 p-5 ${UI.card}`, noValidate: true },
    h('label', { for: 'knowledge-question', className: UI.label }, 'Tu pregunta'),
    input,
    h('p', { id: 'knowledge-hint', className: 'mt-1 text-xs text-slate-500' },
      'Las respuestas salen solo de los documentos de Nexova (líneas de servicio, precios, SLA y objeciones) y citan su fuente.'),
    h('div', { className: 'mt-3 flex flex-wrap gap-2' }, ...examples),
    h('div', { className: 'mt-4 flex justify-end' }, submit)) as HTMLFormElement;

  form.addEventListener('submit', event => {
    event.preventDefault();
    const question = input.value.trim();
    if (question.length < QUESTION_MIN || question.length > QUESTION_MAX) {
      input.setAttribute('aria-invalid', 'true');
      result.replaceChildren(h('p', { role: 'alert', className: UI.fieldError, dataset: { state: 'invalid' } },
        `Escribe una pregunta de entre ${QUESTION_MIN} y ${QUESTION_MAX} caracteres.`));
      return;
    }
    input.removeAttribute('aria-invalid');
    if (!ctx.knowledgeApi) {
      result.replaceChildren(h('div', { role: 'alert', className: UI.error, dataset: { state: 'error' } },
        'La base de conocimiento no está disponible en esta página.'));
      return;
    }
    submit.disabled = true;
    submit.textContent = 'Buscando…';
    result.replaceChildren(h('p', { className: 'text-slate-500', dataset: { state: 'loading' } }, 'Buscando en los documentos de Nexova…'));
    ctx.knowledgeApi.ask(question).then(({ answer }) => {
      result.replaceChildren(h('section', { className: `p-5 ${UI.card}`, 'aria-labelledby': 'knowledge-answer-title', dataset: { state: 'answer' } },
        h('h2', { id: 'knowledge-answer-title', className: 'text-lg font-semibold' }, 'Respuesta'),
        h('p', { className: 'mt-1 text-sm text-slate-500' }, question),
        h('p', { id: 'knowledge-answer', className: 'mt-3 whitespace-pre-line text-slate-900' }, answer)));
    }, (error: unknown) => {
      // 401: the HTTP client already cleared the session and routed to login.
      if (error instanceof ApiError && error.status === 401) return;
      result.replaceChildren(h('div', { role: 'alert', className: UI.error, dataset: { state: 'error' } }, errorText(error)));
    }).finally(() => {
      submit.disabled = false;
      submit.textContent = 'Preguntar';
    });
  });

  ctx.root.append(
    pageHeader('Ventas · Base de conocimiento', 'Pregunta a la base de conocimiento',
      'Respuestas para el equipo comercial sobre las líneas de servicio, precios, SLA y objeciones de Nexova, con la fuente de cada dato.'),
    form, result);
}
