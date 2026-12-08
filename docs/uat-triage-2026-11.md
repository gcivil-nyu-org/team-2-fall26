# November testing-party triage

Reviewed reports #135-#183 against `Team 2 SemesterPilot - Testing Party.pdf`,
the existing user stories and the implementation at develop `cc5020b`.
An enhancement is not being called a broken implemented feature. Mixed reports
are split rather than dismissed wholesale. No reports were closed automatically.

The guide includes accounts/profile/privacy, coursework, availability and study
planning, friends/messages, community creation/comments/saving/sharing, and event
browsing/filtering/saving. Its exclusions are comment editing/deletion, food
search/filters/likes at the testing release, event campus/invitation/attendance/
recommendation features, admin moderation/stats, reset-email delivery for the
fake test mailboxes, profile-picture persistence after redeploy, and reporting.
It says anything else is fair game. None of the exclusions justify ignoring
input crashes or failures in otherwise supported flows.

## Decisions

| Issue | Decision | Evidence and action |
| --- | --- | --- |
| #135 | Bug, fixed | Badge summed overlapping durations even though save rejects them. Total now uses the union of intervals per weekday, including nested overlaps and midnight. |
| #136 | Bug, fixed | Search intentionally includes descriptions; placeholder now says so. |
| #137 | Bug, fixed | Disabled buttons incorrectly used the wait cursor even when no request was running. They now use a disabled cursor. |
| #138 | Bug, fixed with #153 | Course form swallowed errors without field messages. General failure/session-expiry feedback now preserves entered values. |
| #139 | Expected privacy behavior | Public author payload honors `show_email`. A nameless author falls back to the email only if that user has email visibility enabled; hiding it produces a generic student name. Default privacy policy changes would be a separate product decision. |
| #140 | Bug, prevention and recovery added | Coursework dates now validate 1900-2100 on server and inputs. An opt-in `repair_deadline` command can inspect/correct an existing unreadable timestamp without loading it as a Python datetime. No production rows were changed. Albert class-calendar imports now use the same 1900-2100 range, so a class time can't store year 10000 either. |
| #141 | Enhancement/design gap | Exams have only a start timestamp, no duration or end. Exam calendar blocks/conflicts require a duration model and agreed default for existing exams. Do not silently invent a two-hour busy interval. Keep as follow-up, rather than claiming conflict handling already exists. |
| #142 | Bug, fixed | Past incomplete sessions remain history but no longer reduce remaining workload. Completed sessions and upcoming preserved sessions still count, only up to the deadline. |
| #143 | Bug, fixed | Confirmed saved events now block generation, using interval overlap and account ownership. Cancelled events do not block. |
| #144 | Bug, fixed | Rescheduling warns about crossing the item's deadline or moving into the past; explicit confirmation remains available. |
| #145 | Mixed | Missing exam deletion is an additional feature (guide promises adding exams). Misleading course-deletion warning is fixed: it now includes assignments, exams, study sessions and imported meetings. |
| #146 | Not a recurrence bug for the supplied file | The example defines recurrence at 14:00 UTC (`Z`). That is 10:00 Eastern in summer and 09:00 in winter. For a fixed New York wall-clock recurrence the export must use `TZID=America/New_York`. Changing UTC recurrence expansion to local time would change the meaning of the file. Existing local-time/DST tests cover the supported Albert export. |
| #147 | Enhancement, same request as #170 | Automatic conversation refresh is not implemented; sending and viewing history are supported. Live updates/polling are a separate UX improvement, not an explicitly promised guide behavior. |
| #148 | Mixed | Unbounded submitted descriptions are a resource/validation bug: server now limits new/edited descriptions to 5,000 characters and the input matches. Existing content is not truncated. Feed/saved/comment pagination and response previews are a separate scalability change; adding them requires preserving current filter and saved-state behavior and is deferred. |
| #149 | Bug, fixed | Search/category NUL input is rejected with 400 before reaching PostgreSQL. |
| #150 | Expected discovery behavior / privacy enhancement | Friend requests intentionally resolve an exact email in this authenticated student directory and report unavailable recipients. Neutral account-discovery responses or rate limiting would be a separate privacy design change; password reset has a different anti-enumeration contract. |
| #151 | Bug, fixed | Active social queries exclude deactivated users. Inactive users cannot receive new friend requests or messages; stored friendships/history are preserved for reactivation. |
| #152 | Bug, fixed | Completing coursework cancels its future incomplete sessions, including locked ones. This explicit completion action does not mark unperformed work as completed or erase past/completed sessions. |
| #153 | Bug, fixed | Profile, course, assignment and exam saves now surface general failures as well as field errors. |
| #154 | Bug, fixed | Required coursework/community text rejects invisible-only values; joiners and combining marks inside real text are preserved. |
| #155 | Bug, fixed | Ambiguous/nonexistent Eastern times get a readable clocks-change explanation. Existing saved instants are preserved on unchanged edits. |
| #156 | Bug, fixed through accurate labeling | Dashboard counts all owned courses; labels now say Total courses / across all semesters / My courses. No new semester filtering policy is invented. |
| #157 | Enhancement | Blocking and resend cooldowns have no model or supported flow. Declining is implemented; the current design explicitly permits trying again. Treat anti-abuse controls as follow-up work. |
| #158 | Bug, fixed | Missing/private coursework gets the not-found recovery UI rather than an unrelated sign-in link or endless retry. Ownership protections remain intact. |
| #159 | Bug, warning added | Manual reschedules over two hours get an explicit length warning. The user can confirm; the generator's two-hour cap is not silently imposed on manual scheduling. |
| #160 | Bug, fixed | Dashboard greeting prefers the saved first name over the email prefix. |
| #161 | Bug, fixed | An inactive account gets reactivation guidance only after its password is verified. Wrong passwords retain the generic error. No tester account was deleted. |
| #162 | Bug, fixed | Bio counter counts Unicode code points, matching Django's character limit instead of JavaScript UTF-16 units. |
| #163 | Bug, fixed | Reschedule field errors no longer also show a generic server-failure banner. |
| #164 | Bug, fixed | Successful course/assignment/exam saves replace the form's history entry. |
| #165 | Bug, fixed | Successful course deletion replaces the deleted page in history. Any older stale URL also has proper not-found recovery. |
| #166 | Bug, warning added | Coursework payload/UI warns when unfinished upcoming sessions extend beyond its deadline. Sessions remain intact; the student can reschedule or regenerate instead of an edit silently moving locked sessions. |
| #167 | Enhancement | Standalone coursework creation has no uniqueness contract. Similar assignments/exams can legitimately coexist. Albert import deduplication is already a separate supported contract. Exact-duplicate warnings can be designed separately without imposing new uniqueness constraints. |
| #168 | Enhancement | Semester is a course label; no fixed semester date boundaries or deadline-vs-semester validation are defined. Do not reject legitimate unusual course dates using invented term rules. |
| #169 | Enhancement | Recency ordering is useful but conversation contacts are intentionally alphabetical today. No promised ordering is broken. |
| #170 | Duplicate enhancement | Same automatic-conversation-refresh request as #147. |
| #171 | Expected access restriction, UX follow-up | Reading/writing conversations deliberately requires a current friendship. Read-only history after unfriending would be a privacy/product change. Messages are retained rather than deleted. |
| #172 | Bug, fixed with #135 | Availability validation now checks every overlapping pair and highlights every affected block, including nested intervals. |
| #173 | Bug, fixed | Conversation/list headings no longer repeat the same email as their subtitle. Privacy filtering is unchanged. |
| #174 | Enhancement relative to existing policy | Discovery and Save explicitly allow only not-yet-started events; UI and implementation notes state this. Showing/saving ongoing events and changing date filtering to interval overlap is a product policy change, not a regression in current behavior. |
| #175 | Valid deployment bug; rollout still required | Immediate 404s were not excluded by the redeploy-persistence caveat. Production uploads now fail clearly instead of claiming success when media storage is unconfigured. Actual delivery requires completing #90's S3 configuration/acceptance tests. No AWS changes or deployment were performed. |
| #176 | Enhancement | Dashboard reminders are explicitly pre-session reminders. An in-progress-session panel is useful additional behavior, not currently implemented. |
| #177 | Bug, fixed | Inactive accounts receive no reset mail and cannot confirm a reset. Request response remains neutral. The fake-mailbox exclusion is about delivery, not this account-state bug. |
| #178 | Bug, fixed | Manual moves now warn on imported class meetings and confirmed saved events as well as other sessions and availability. |
| #179 | Bug, fixed | Generation clears upcoming unlocked incomplete sessions even when there is nothing left to plan; locked/completed/past sessions are retained. |
| #180 | Bug, fixed | Sign-in return navigation preserves pathname, query and hash. |
| #181 | Bug, fixed | Reset/change-password reject null and non-string passwords with 400. |
| #182 | Bug, fixed | Permanent-account-delete copy lists coursework, study sessions, community content, messages, friendships and saved items. No deletion behavior changed. |
| #183 | Bug, fixed | Calendar week controls modify only the week query parameter, retaining the import panel and other URL state. |

## Important follow-ups

- This branch has not changed production data or AWS configuration. Review
  #175/#90 with the deployment operator and verify a new photo on the real
  instance. The upload guard prevents false success; it does not configure S3.
- For an already corrupt #140 record, back up the database and inspect it with
  `python manage.py repair_deadline assignment ID`. This is a dry run. Only an
  explicit operator-selected `--deadline YYYY-MM-DDTHH:MM --apply` changes the
  selected row; `exam ID` is supported too. This deliberately avoids deleting
  coursework or silently guessing a replacement deadline.
- #146 reference: [RFC 5545, DATE-TIME and recurrence rules](https://www.rfc-editor.org/rfc/rfc5545.html).
- New reports submitted after #183 are not included in this batch.

## Verification

- All 720 Django tests pass against a separate SQLite test database. The local
  run uses Django's MD5 test password hasher for speed; production settings are
  unchanged. Backend line/branch coverage is 96.27%.
- All 266 React tests and 18 JavaScript utility tests pass. Frontend line
  coverage is 81.85% (the existing coverage policy reports these separately).
- Production frontend build, missing-migration check and `git diff --check`
  pass. The built JavaScript and CSS are updated alongside their source.
- Navigation regression tests exercise signing in back to an Albert-import
  URL, saving/deleting a course and using browser Back, and changing calendar
  weeks without losing other query parameters.
- No schema migration is required. No production database, deployment, issue
  state, or AWS configuration was changed.
