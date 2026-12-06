---
pack: ui-product
summary: Product UI rules for screens, controls, dialogs, layout and motion.
detect:
  - package.json :: "(react|preact|vue|svelte|solid-js|@angular/core)"\s*:
diff:
  - "**/*.tsx"
  - "**/*.jsx"
  - "**/*.vue"
  - "**/*.svelte"
  - "**/*.css"
  - "**/*.scss"
roles: [implementer, plan, reviewer:architecture, reviewer:style]
---

# Product UI

## Screens and controls

- **UI 1.** Show each fact one time on a screen. When the header, breadcrumb or parent row shows a value, a child refers to it and does not repeat it.
- **UI 2.** Define each action one time: one component, one handler, one permission and applicability check. Each menu, toolbar and detail view that offers the action uses that definition.
- **UI 3.** When an action belongs to the surface but cannot act now (state, selection, input, loading), keep the control in its location and disable it. Show the reason near it, or in its accessible description. Do not hide it and do not move the layout.
- **UI 4.** Remove an action only in three cases. The user has no permission. The control shows a capability the user must not see. The action can never apply on this surface.
- **UI 5.** An empty state offers the way out: the action that creates the first item, or a link to the place that manages the items. A list or table with no rows shows a message, not only its header.
- **UI 6.** A selector that lists items configured on a different page has a last option that opens that page. When the list is empty, that option is the content. An empty or disabled selector is never a dead end.
- **UI 7.** Use the native element (`button`, `a`, `input`, `select`, `dialog`) before a custom widget. It has focus, keyboard and accessibility behaviour built in. A custom widget must give the same behaviour.
- **UI 8.** A dialog moves focus into itself when it opens, keeps focus inside while open, and returns focus to its trigger when it closes. Escape closes it. Initial focus goes to Cancel, the first text field or the dialog itself, never to a destructive or confirming choice.
- **UI 9.** Split a non-trivial component into a container (data, actions, navigation, domain mapping) and a display component (props in, markup out). The display component takes plain local types, not domain or database models, and renders in isolation without mocks.
- **UI 10.** A display component receives an action that can be unavailable as an explicit empty value (`null`) that means "disabled". The action is not an optional property that can be forgotten.
- **UI 11.** Build surfaces from the design-system containers (card, section, list item, table frame). Do not make a new rounded, bordered box by hand.
- **UI 12.** Take colours from semantic theme tokens. Check the contrast of a new colour value. Keep a visible focus indicator on `:focus-visible` for each interactive element.
- **UI 13.** Do not use `display: none` on a live region (`role="status"`, `role="alert"`, `output`). An empty live region must exist before it speaks.

## Layout

- **UI 14.** A hover-revealed control, a loading placeholder and a validation message keep the geometry of the final state. Nothing moves when they appear.
- **UI 15.** Size a pane, rail or split view with container queries, not viewport breakpoints. A pane does not follow the viewport width.
- **UI 16.** Check each changed screen at a desktop width and a phone width (about 390 px). The page has no horizontal overflow, and fixed or floating elements cover no control.
- **UI 17.** Nested rounded surfaces are concentric: outer radius = inner radius + padding. Do not curve a one-side coloured border around a rounded corner; use an inset rail or a tint.

## Motion

- **UI 18.** Use CSS transitions and animations first. Use an animation library only for gesture physics, interruptible layout animation or complex orchestration. Do not animate a primitive that already animates itself.
- **UI 19.** Animate only `transform` and `opacity`. Do not animate width, height, margin or padding. Transition only the properties that change; never transition `all`.
- **UI 20.** Keep ordinary transitions short (under about 300 ms). Entering motion eases out. An exit is shorter and more subtle than its enter. A state toggle does not animate on first render.
- **UI 21.** Respect the reduced-motion preference in CSS and in script. With it, stop parallax and autoplay, and replace movement with a fade or no change.
- **UI 22.** Motion never blocks input and never gates function. The control works during the animation and without it. An animation that the user interrupts goes to the new state from where it is.
- **UI 23.** Give each animated list item a stable key, not its index. Keep a stagger small (about 50 to 100 ms per item) and stop it after about 20 items.
