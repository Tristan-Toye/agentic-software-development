---
pack: react
summary: React state and effect ownership, integration hooks and their lifecycle tests.
detect:
  - package.json :: "react"\s*:
diff:
  - "**/*.tsx"
  - "**/*.jsx"
  - "**/use*.ts"
  - "**/use*.js"
roles: [implementer, unit-test-author, reviewer:architecture, reviewer:style, reviewer:performance]
---

# React

An effect is an escape hatch. It synchronizes a component with an external
system: a timer, a subscription, a browser API, an observer or a third-party
widget. "This code must run after rendering" is not a reason for an effect.
A rendering compiler does not change this rule.

- **REACT 1.** Before you add an effect, give the work to the narrowest owner
  that fits. In this order:
  - a value that rendering can calculate: calculate it while rendering, not in
    state that an effect keeps current;
  - work that a user action starts: do it in the event handler;
  - initial data: load it on the server or in the route loader;
  - a subtree that must start again: change its `key`;
  - a value from an external store: read it with the external-store hook
    (`useSyncExternalStore`);
  - a real external system: synchronize it through one named integration hook.
- **REACT 2.** Do not call an effect hook (`useEffect`, `useLayoutEffect`)
  directly in a feature component. Use an integration hook that exists, or
  extract one. Its name says the external system (for example,
  `useVisiblePolling`, `useChannelSubscription`).
- **REACT 3.** Do not hide an effect in a generic wrapper (for example,
  `useMountEffect`, or a hook that takes a callback and a dependency array).
  The wrapper hides the external system and the dependencies from review.
- **REACT 4.** An integration hook takes explicit inputs. It does not take an
  effect callback or a dependency array from its caller.
- **REACT 5.** Declare every reactive dependency. Never disable or mislead the
  dependency lint rule. When the dependency list is wrong for the behaviour,
  change the structure of the hook, not the list.
- **REACT 6.** Make setup and cleanup symmetric. Each subscription, listener,
  timer or connection that setup opens, cleanup closes. The hook stays correct
  when the framework runs setup, cleanup and setup again (strict mode).
- **REACT 7.** Use an effect event (`useEffectEvent`) only for non-reactive
  logic that an effect calls. Do not pass it to another component or hook. Do
  not rely on its identity.
- **REACT 8.** Use a layout effect only for DOM work that must finish before
  the browser paints (measure, then position). All other work uses a normal
  effect.
- **REACT 9.** A reusable hook has lifecycle tests: setup, a changed input,
  cleanup, and remount where they apply.
- **REACT 10.** To refactor an effect, find the job it does and move that job
  to its owner (REACT 1). Do not keep the effect and only wrap it in a hook.
