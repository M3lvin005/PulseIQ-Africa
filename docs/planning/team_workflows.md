# Saved team work and outcome comparisons

The existing saved-investigation screen now supports server-side search and
assignment, status and due-work filters. Search matches a literal substring of
the finding, case identifier or current responsible-person label; it does not
search raw source rows or private account fields. Search text is limited to 120
characters. SQL values are parameters and `%`/`_` have no wildcard meaning.

“Assigned to me” uses the authenticated actor, never an actor identifier supplied
by the browser. Due views use the current UTC day; overdue is strictly before
today, today is inclusive, and the seven-day view includes today through six days
later. Every due-specific view excludes resolved investigations. “No due date”
means unresolved work without a due date. Current assignments come from the
latest append-only case event. Existing assignment, independent resolution,
revision-conflict recovery and uncertain-write idempotency rules remain in force.

Directory cursors are bound to actor, tenant, endpoint and the digest of all
filters. A cursor cannot be reused with another search or assignment view. The
directory uses keyset pagination; concurrent changes can change later pages.
Refresh restarts the view and returns current permitted work. It is not a frozen
workspace snapshot, and a page is not presented as a complete workspace total.

The saved outcome page displays exact-source transition charts with a complete
numeric table and cohort references. A cohort fixes the case, baseline run,
follow-up run, recorded action, attested observation date, human definition and
minimum follow-up window. Repeated observations of the same pseudonymous matched
record count once, using the latest captured observation in that exact cohort.
The screen separately displays the number of saved captures and distinct matched
records. Different cohorts are never pooled into a workspace default rate.

Capture comparison accepts two observations only when their pseudonymous record
linkage, baseline run, definition version and human definition agree. It displays
both exact follow-up runs, action revisions, attested dates, windows and observed
flags. A flag difference is descriptive: it establishes neither cure, business
improvement nor causal impact. Cohort selection and capture comparisons read the
persisted history after a fresh sign-in; no browser-local history substitutes for
saved observations. JSON export includes exact run IDs and evidence digests,
while omitting raw record IDs, author identifiers, free-text reasons and the
linkage digest.

Native labelled selects, buttons, fieldsets, live status, exact tables and normal
focus behavior provide keyboard alternatives to the charts. Source tests execute
the shipped scripts for search encoding, clear/reset, cohort display, mismatched
capture rejection and lost-response recovery. These checks do not establish live
browser, screen-reader, provider or representative-user acceptance. Real-service
pilot prerequisites and the release acceptance register remain open.
