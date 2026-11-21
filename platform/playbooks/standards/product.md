## Production standards: product quality

Details make people use an app. The screen spec names each screen's rules, the frontend
builds them, the design review checks them; only for real features and data.

Lists
- P1 Server-side search (debounced) and filters on the main fields (status, owner, dates);
  applied filters as removable chips with "Clear all"; a live count ("12 invoices").
- P2 Sortable columns, a stated default; search, filters, sort and page kept in the URL.
- P3 No match is not empty: "No invoices match "acme"", the query kept, "Clear filters".
- P4 Where people act on many rows: checkboxes, select all, a bar "3 selected" with actions,
  one request per batch.
- P5 Below 640 px a table becomes cards (title, status, 2-3 values, row menu).

Feedback
- P6 Reversible actions (archive, complete, delete with restore) act at once, toast with
  "Undo"; irreversible or costly ones confirm in `ConfirmDialog` naming item and outcome
  ("Delete 3 invoices" / "Keep").
- P7 Optimistic only for quick toggles (done, star, status), reverted with a message on
  failure; never money or stock.
- P8 Toasts confirm success; errors stay where they happened (field or `Alert`).
- P9 Skeletons in the content's shape; a busy button while its action runs; never blank.

Forms and data
- P10 Every record has the fields its domain needs (a customer: name, mobile, email, address,
  GSTIN, notes...), each with type, required, format and limits, in spec, form, list, detail
  and API alike.
- P11 Validate on blur and submit; say how to fix ("Enter a 10-digit mobile number"), never
  "invalid"; a failed submit keeps the values and focuses the first error.
- P12 The kit's typed controls: Combobox past 10 options, NumberInput with unit or ₹,
  FileDropzone naming types and size; phone and email with autocomplete.
- P13 Long forms: sections or a Stepper, a saved draft, a warning before leaving unsaved work.
- P14 `Intl` formats: "21 Nov 2026", recent times relative ("2 h ago", exact on hover),
  `₹1,23,456.00` (`en-IN`) unless the business says otherwise; UTC instants, plain dates.

Guidance
- P15 Empty states say what will appear and offer the action ("Add your first patient").
- P16 Dashboard = what needs me today: 3-4 KPIs for a period with the change from the last,
  an attention list (overdue, due soon, low stock), recent activity, a setup checklist until
  done. Real data only.
- P17 One question per chart: lines for trends, sorted bars to compare, labelled axes and
  units; no 3D, gauges or pies past 3 slices.

Power and trust
- P18 Each feature adds its pages and create actions to the `CommandMenu` (Ctrl/⌘+K);
  shortcuts shown in menus; single-key ones only while the list has focus.
- P19 Shared records show an activity timeline on their detail page (who, what, when).
- P20 Notify about what others or the system did (assigned, due tomorrow, low stock), never
  your own actions; unread first, mark all read.
- P21 CSV export of the filtered view ("Export 42 rows"); CSV import: template, preview
  marking bad rows, summary.
- P22 Documents people hand over (invoice, receipt, ticket, prescription, itinerary, recipe)
  print cleanly (`@media print`) or download as PDF.
- P23 Targets 24 px+ (44 on touch screens); focus never under sticky bars; drag has a button
  alternative; results and saves announced (`role="status"`).

Real delight only: a greeting with today's date, progress toward a goal in the data, a real
milestone ("All invoices paid this month"), 150-250 ms transitions, no layout shift; never
invented numbers or decorative motion.

<!--
Sources (checked 2026-11; maintainers' notes, not rendered into prompts):
P1-P3  NN/g Data tables https://www.nngroup.com/articles/data-tables/ ;
       NN/g Applying filters https://www.nngroup.com/articles/applying-filters/ ;
       Baymard Applied filters https://baymard.com/blog/how-to-design-applied-filters ;
       Cloudscape Filter persistence https://cloudscape.design/patterns/general/filter-patterns/filter-persistence-in-collection-views/ ;
       Cloudscape Saved filter sets https://cloudscape.design/patterns/general/filter-patterns/saved-filter-sets/ ;
       NN/g No results https://www.nngroup.com/articles/search-no-results-serp/
P4     NN/g Bulk actions https://www.nngroup.com/videos/bulk-actions-design-guidelines/
P5     NN/g Mobile tables https://www.nngroup.com/articles/mobile-tables/ ;
       Chrome responsive table https://developer.chrome.com/docs/modern-web-guidance/guides/ui-atoms/responsive-table.md.txt
P6     NN/g Confirmation dialogs https://www.nngroup.com/articles/confirmation-dialog/ ;
       Smashing Dangerous actions https://www.smashingmagazine.com/2024/09/how-manage-dangerous-actions-user-interfaces/
P7     Smashing Optimistic UI https://www.smashingmagazine.com/2016/11/true-lies-of-optimistic-user-interfaces/
P8     NN/g Indicators, validations, notifications https://www.nngroup.com/articles/indicators-validations-notifications/ ;
       Material snackbars https://m1.material.io/components/snackbars-toasts.html ;
       W3C Status messages https://www.w3.org/WAI/WCAG22/Understanding/status-messages.html
P9     NN/g Skeleton screens https://www.nngroup.com/articles/skeleton-screens/ ;
       NN/g Response times https://www.nngroup.com/articles/response-times-3-important-limits/
P10-11 NN/g Form design https://www.nngroup.com/articles/web-form-design/ ;
       Baymard Inline validation https://baymard.com/blog/inline-form-validation ;
       GOV.UK Validation https://design-system.service.gov.uk/patterns/validation/ ;
       GOV.UK Error message https://design-system.service.gov.uk/components/error-message/ ;
       NN/g Error messages https://www.nngroup.com/articles/error-message-guidelines/
P12    GOV.UK Phone numbers https://design-system.service.gov.uk/patterns/telephone-numbers/ ;
       GOV.UK Text input https://design-system.service.gov.uk/components/text-input/ ;
       GOV.UK Dates https://design-system.service.gov.uk/patterns/dates/
P13    Primer Saving https://primer.style/ui-patterns/saving ;
       W3C Redundant entry https://www.w3.org/WAI/WCAG22/Understanding/redundant-entry.html
P14    MDN Intl.NumberFormat https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/Intl/NumberFormat ;
       W3C Time and time zones https://www.w3.org/TR/timezone/
P15    NN/g Empty states https://www.nngroup.com/articles/empty-state-interface-design/ ;
       NN/g Onboarding vs contextual help https://www.nngroup.com/articles/onboarding-tutorials/
P16-17 NN/g Dashboards https://www.nngroup.com/articles/dashboards-preattentive/ ;
       NN/g Choosing chart types https://www.nngroup.com/articles/choosing-chart-types/ ;
       NN/g Vanity metrics https://www.nngroup.com/articles/vanity-metrics/
P18    NN/g Accelerators https://www.nngroup.com/articles/ui-accelerators/ ;
       Superhuman Command palette https://blog.superhuman.com/how-to-build-a-remarkable-command-palette/ ;
       W3C Character key shortcuts https://www.w3.org/WAI/WCAG22/Understanding/character-key-shortcuts.html
P19    DWP Timeline https://design-system.dwp.gov.uk/components/timeline
P20    NN/g Push notifications https://www.nngroup.com/articles/push-notification/ ;
       Smashing Notifications UX https://www.smashingmagazine.com/2025/07/design-guidelines-better-notifications-ux/
P21    Smashing Data importer https://www.smashingmagazine.com/2020/12/designing-attractive-usable-data-importer-app/
P22    Smashing Print stylesheets https://www.smashingmagazine.com/2018/05/print-stylesheets-in-2018/
P23    W3C What's new in WCAG 2.2 https://www.w3.org/WAI/standards-guidelines/wcag/new-in-22/ ;
       W3C Target size https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html ;
       W3C Focus not obscured https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html ;
       NN/g Touch targets https://www.nngroup.com/articles/touch-target-size/
Delight NN/g Microinteractions https://www.nngroup.com/articles/microinteractions/ ;
       NN/g Animation duration https://www.nngroup.com/articles/animation-duration/ ;
       NN/g Aesthetic-usability effect https://www.nngroup.com/articles/aesthetic-usability-effect/
-->
