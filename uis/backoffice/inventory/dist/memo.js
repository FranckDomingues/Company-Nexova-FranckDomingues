/**
 * `useMemo` for this framework-free SPA: `createMemo(compute)` returns a function that recomputes only when
 * one of its dependencies changes identity (`Object.is`, exactly React's rule) and otherwise returns the
 * cached value. Dependencies are passed explicitly on every call, like React's dependency array.
 */
export function createMemo(compute) {
    let lastDeps;
    let value;
    return (...deps) => {
        const changed = !lastDeps || deps.length !== lastDeps.length || deps.some((dep, i) => !Object.is(dep, lastDeps[i]));
        if (changed) {
            value = compute(...deps);
            lastDeps = deps;
        }
        return value;
    };
}
