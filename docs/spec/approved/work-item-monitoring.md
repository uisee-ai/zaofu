# Work item delivery and monitoring

**Source** · webchat:01a21ba3-943a-7942-8fcd-2a1208fe2b6e, approved scope of the local zaofu-loop-studio.html review.
[Implementation task](../../../tasks/done/2026-12-24-1528-approved-work-item-monitoring.md)

## Problem and decision

Delivery duplicates the starting point for work. Operators need to see why a run stopped, follow the return path and inspect evidence. Place delivery under Work items. Keep the existing projection routes for bookmarks, project summaries and features without a linked issue. Use the selected two-entry monitoring layout, regardless of the prototype's comparison controls.

## Scope

- Work items provides access to all deliveries and to the selected feature when there is an explicit link. Preserve existing controls, permissions, selectors, run, graph and goal detail.
- Loop shows the observed stage chain, rework and replanning, current outcome and an expandable replay with stepping and speed. Separate the latest projection from replayed evidence. Retain the task timeline, attempts, completion chain, family cards, diagnostics, subscribers and workflow context. Support small screens, both themes and reduced motion.
- Traces adds status facets, reset, sortable start and duration, duration bars and context links. Retain all filters, selection, drilldown and operations access.
- Exclude example data, comparison controls, inferred business outcomes, speculative links, changes to storage, provider calls or kernel actions.

## Acceptance

1. Open Work items, select a linked feature and follow delivery, then open a saved runs or graph URL -> verify: Work items remains selected, the feature scope survives mode changes and all deliveries remain accessible.
2. Inspect a project with activity and another without business execution -> verify: projections remain project-bound, replay reflects ordered observations only, the latest summary stays identified and idle projects show no invented attempts. Inspect all four detail sections and follow available evidence.
3. Filter and sort traces and inspect a result -> verify: preserve multi-value attributes, time and event information, keep detail navigation and raw evidence available, handle zero matches and clear filters.
4. Run affected behavior tests, type and build checks, deploy assets, then exercise the UI with the in-app browser -> verify: distinguish real project evidence from controlled cases and document limitations.

## Open questions and owner

None blocking. The owner selected two monitoring entries and retention of existing dimensions. The current API determines which records can be replayed.

## Verification

Implemented and verified on the approved branch. The linked task records the build checks and in-app browser results for a delivery run and a recovery project. Both used read-only instances with the same assets as the local deployment. Paired return paths were covered by model tests. The live samples had no paired returns.
