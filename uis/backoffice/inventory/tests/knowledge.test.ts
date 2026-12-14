/** Task 20 — company knowledge base (RAG): the backoffice view over POST /knowledge/query. */
import { PATHS } from '../src/context';
import { EXAMPLES } from '../src/views/knowledge';
import { $, defaultBackend, flush, mountApp, setValue, submit } from './helpers';

const ANSWER = 'La garantía de reposición es de 6 meses sin coste adicional.\nFuente: hiring-process-sla — Garantía';
type Reply = { status?: number; body?: unknown };
const backend = (reply: () => Reply) => defaultBackend({ 'POST /knowledge/query': reply });
const state = () => document.querySelector('#knowledge-result [data-state]')?.getAttribute('data-state');

describe('knowledge base (/backoffice/inventory/knowledge)', () => {
  it('sends the trimmed question with the bearer token and shows the cited answer', async () => {
    const { calls } = await mountApp(PATHS.knowledge, { handler: backend(() => ({ body: { answer: ANSWER } })) });
    expect(document.title).toBe('Base de conocimiento · Nexova Backoffice');
    expect(document.querySelector('h1')!.textContent).toBe('Pregunta a la base de conocimiento');
    setValue('#knowledge-question', '  ¿Cuál es la garantía de reposición?  ');
    await submit('#knowledge-form');
    const call = calls.find(c => new URL(c.url).pathname === '/knowledge/query')!;
    expect(call.method).toBe('POST');
    expect(call.body).toEqual({ question: '¿Cuál es la garantía de reposición?' });
    expect(call.headers.Authorization).toBe('Bearer header.payload.signature');
    expect(state()).toBe('answer');
    expect($('#knowledge-answer').textContent).toBe(ANSWER);
    expect(($('#knowledge-form button[type="submit"]') as HTMLButtonElement).disabled).toBe(false);
  });

  it('shows a loading state and blocks a second submit while waiting', async () => {
    let release!: (reply: Reply) => void;
    const pending = new Promise<Reply>(resolve => { release = resolve; });
    const { calls } = await mountApp(PATHS.knowledge, { handler: defaultBackend({ 'POST /knowledge/query': () => pending as unknown as Reply }) });
    setValue('#knowledge-question', '¿Cuánto cuesta la selección?');
    $('#knowledge-form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await flush(1);
    expect(state()).toBe('loading');
    const button = $('#knowledge-form button[type="submit"]') as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(button.textContent).toBe('Buscando…');
    release({ body: { answer: 'El fee es el 22% del salario bruto anual.' } });
    await flush();
    expect(state()).toBe('answer');
    expect(button.disabled).toBe(false);
    expect(calls.filter(c => new URL(c.url).pathname === '/knowledge/query')).toHaveLength(1);
  });

  it('rejects too-short questions in the browser without calling the API', async () => {
    const { calls } = await mountApp(PATHS.knowledge, { handler: backend(() => ({ body: { answer: 'x' } })) });
    setValue('#knowledge-question', ' a ');
    await submit('#knowledge-form');
    expect(state()).toBe('invalid');
    expect($('#knowledge-question').getAttribute('aria-invalid')).toBe('true');
    expect(calls.some(c => new URL(c.url).pathname === '/knowledge/query')).toBe(false);
  });

  it('tells "service unavailable" (503) apart from an answer', async () => {
    await mountApp(PATHS.knowledge, { handler: backend(() => ({ status: 503, body: { detail: 'Knowledge base unavailable' } })) });
    setValue('#knowledge-question', '¿Qué líneas de servicio ofrece Nexova?');
    await submit('#knowledge-form');
    expect(state()).toBe('error');
    expect($('#knowledge-result [role="alert"]').textContent)
      .toBe('La base de conocimiento no está disponible en este momento. Inténtalo de nuevo en unos minutos.');
    expect(document.querySelector('#knowledge-answer')).toBeNull();
  });

  it('sends the user to login when the session expires (401)', async () => {
    await mountApp(PATHS.knowledge, { handler: backend(() => ({ status: 401, body: { detail: 'Invalid or expired bearer token' } })) });
    setValue('#knowledge-question', '¿Qué líneas de servicio ofrece Nexova?');
    await submit('#knowledge-form');
    expect(window.location.pathname).toBe(PATHS.login);
  });

  it('fills the question from an example', async () => {
    await mountApp(PATHS.knowledge, { handler: backend(() => ({ body: { answer: 'x' } })) });
    const buttons = [...document.querySelectorAll<HTMLButtonElement>('[data-example]')];
    expect(buttons.map(b => b.textContent)).toEqual(EXAMPLES);
    buttons[1].click();
    expect(($('#knowledge-question') as HTMLTextAreaElement).value).toBe(EXAMPLES[1]);
  });
});
