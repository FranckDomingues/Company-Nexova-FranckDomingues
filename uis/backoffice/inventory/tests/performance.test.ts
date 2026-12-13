/** PERF-04: route-level lazy loading and the useMemo-equivalent (CACHING_REPORT.md). */
import * as fs from 'node:fs';
import * as path from 'node:path';
import type { ViewContext } from '../src/context';
import { lazyView } from '../src/lazy';
import { createMemo } from '../src/memo';

describe('createMemo (useMemo semantics)', () => {
  test('recomputes only when a dependency changes identity', () => {
    const compute = jest.fn((list: number[], factor: number) => list.map(n => n * factor));
    const memo = createMemo(compute);
    const list = [1, 2, 3];
    const first = memo(list, 2);
    expect(memo(list, 2)).toBe(first);
    expect(compute).toHaveBeenCalledTimes(1);
    expect(memo([1, 2, 3], 2)).not.toBe(first); // same contents, new array: dependencies changed
    expect(memo(list, 3)).toEqual([3, 6, 9]);
    expect(compute).toHaveBeenCalledTimes(3);
  });

  test('NaN dependencies are stable, like React (Object.is)', () => {
    const compute = jest.fn((value: number) => [value]);
    const memo = createMemo(compute);
    memo(Number.NaN);
    memo(Number.NaN);
    expect(compute).toHaveBeenCalledTimes(1);
  });
});

describe('lazyView', () => {
  const ctx = {} as ViewContext;

  test('loads the module once, on first render', async () => {
    const view = jest.fn();
    const load = jest.fn(async () => view);
    const lazy = lazyView(load);
    expect(load).not.toHaveBeenCalled();
    await lazy(ctx);
    await lazy(ctx);
    expect(load).toHaveBeenCalledTimes(1);
    expect(view).toHaveBeenCalledTimes(2);
  });

  test('a failed download is retried on the next navigation', async () => {
    const view = jest.fn();
    const load = jest.fn().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(view);
    const lazy = lazyView(load);
    await expect(lazy(ctx)).rejects.toThrow('offline');
    await lazy(ctx);
    expect(load).toHaveBeenCalledTimes(2);
    expect(view).toHaveBeenCalledTimes(1);
  });

  test('the lazy views are not imported statically by the app shell', () => {
    const app = fs.readFileSync(path.join(__dirname, '../src/app.ts'), 'utf8');
    for (const name of ['inbound', 'outbound', 'history', 'profile', 'change-password']) {
      expect(app).not.toMatch(new RegExp(`^import .* from './views/${name}.js';$`, 'm'));
      expect(app).toContain(`import('./views/${name}.js')`);
    }
  });
});
