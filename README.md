# SemesterPilot

[![CI — main](https://github.com/gcivil-nyu-org/team-2-fall26/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/gcivil-nyu-org/team-2-fall26/actions/workflows/ci.yml?query=branch%3Amain)
[![Coverage — main](https://raw.githubusercontent.com/gcivil-nyu-org/team-2-fall26/coverage-badges/main.svg)](https://github.com/gcivil-nyu-org/team-2-fall26/actions/workflows/ci.yml?query=branch%3Amain)
[![Coverage — develop](https://raw.githubusercontent.com/gcivil-nyu-org/team-2-fall26/coverage-badges/develop.svg)](https://github.com/gcivil-nyu-org/team-2-fall26/actions/workflows/ci.yml?query=branch%3Adevelop)

A React and Django web app for NYU students to track courses, assignments, and deadlines in one place.

## Tech stack

- React / Vite frontend
- Python / Django JSON API
- SQLite for local dev, Postgres-ready for production (see Database below)
- AWS for hosting
- GitHub + ZenHub for source control and sprint tracking

## Setup

```bash
git clone https://github.com/gcivil-nyu-org/team-2-fall26.git
cd team-2-fall26
python3 -m venv venv
source venv/bin/activate        # venv\Scripts\activate on Windows
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
cd frontend
npm install
npm run build
cd ..
python manage.py runserver
```

Visit `http://localhost:8000/` to open the React app.

For frontend development with hot reloading, run Django on port 8000 and then
run `npm run dev` inside `frontend/`. Open `http://127.0.0.1:5173/app/`; Vite
proxies API calls to Django.

Deadline entry and display use Eastern time, regardless of the browser's local
zone. Saved deadlines keep their original due instant.

## Running tests

### Coverage

```sh
pip install -r requirements-dev.txt
python -m coverage run manage.py test
python -m coverage report
python -m coverage html
cd frontend
npm ci
npm run test:coverage
```

Backend coverage measures application code under `apps/`, including branches;
test files and generated database migrations are excluded. The combined line/branch
score must reach **85%** in CI. Deployment settings and third-party packages are
outside this application-code metric.

Frontend coverage measures all source modules through the Vitest component suite,
including modules with no tests. Test files, test setup, and the React mount entry
point (`main.jsx`) are excluded. The Node unit suite also runs, but its execution
is not included in Vitest's coverage totals. Frontend line coverage is reported
separately in the reports; it is not subject to the backend gate.

Each branch's badge shows **combined line coverage**:
`(backend covered lines + frontend covered lines) / (backend executable lines + frontend executable lines)`.
This uses backend line counts, rather than its combined line/branch percentage,
so the two sides use the same metric. Percentages are not averaged. Badges are
green at 85% or higher and red below 85%. For the measured development baseline,
3,047 of 3,509 executable lines were covered (86.83%).

HTML reports are generated at `coverage/backend/html/index.html` and
`frontend/coverage/index.html`. Every successful CI run uploads downloadable
`backend-coverage` and `frontend-coverage` artifacts.

The README has one combined coverage badge for **main** and one for **develop**.
Each tracks its own branch's last successful run. After this workflow lands on
`develop`, a successful run publishes `develop.svg` on the `coverage-badges`
branch; it does not need to reach `main` first. The main badge becomes available
after the first successful main run containing this workflow. Before a branch's
first run, its badge image is unavailable. No Codecov token or external service
is needed. Only the branch badge publishing job receives repository write access;
PR test jobs remain read-only. Failed runs leave the last successful badges in
place; check the adjacent CI badge for the current build status. The workflow
can also be run manually on `main` or `develop` from GitHub Actions.

```bash
python manage.py test
```

Run `npm test` inside `frontend/` for the deadline time-zone and Vite base-path
regression tests, plus study-calendar helpers. Django shell tests use plain static storage so a fresh checkout
does not need a collected manifest; deployments still use WhiteNoise's hashed
assets after `collectstatic`.

GitHub Actions (`.github/workflows/ci.yml`) runs these on every push and pull
request to `develop` and `main`: `makemigrations --check`, the Django tests,
`npm test`, and `npm run build`. Results are in the repo's Actions tab.

## Study availability and calendar (#38, #39)

The React sidebar links to **Availability** (`/app/availability`) and **Study
calendar** (`/app/calendar`). Availability repeats Monday–Sunday and supports
multiple non-overlapping blocks per day. Availability and the calendar use New
York time. The availability migration converts legacy UTC blocks using Eastern
standard time (UTC−05:00), splitting blocks that cross midnight. After migration,
blocks repeat at the same New York wall-clock time through daylight-saving changes.
Saving an empty week clears availability;
the UI explains that availability is required before schedule generation.
Changing availability leaves already scheduled sessions unchanged.

Study sessions belong to an assignment, which supplies their course, task, and
account ownership. The calendar shows sessions overlapping the selected week,
including sessions crossing midnight, with previous/next/this-week navigation.
`?week=YYYY-MM-DD` selects the Monday–Sunday week containing that date.

API endpoints (session authentication and CSRF protection apply):

- `GET /api/study/availability/`: saved blocks and configuration state.
- `PUT /api/study/availability/`: atomically replace the user's weekly blocks;
  body: `{"blocks": [{"weekday": 0, "start_time": "09:00", "end_time": "11:00"}]}`.
  Weekdays run from Monday (0) to Sunday (6). Invalid or overlapping blocks
  return field errors without replacing saved availability.
- `GET /api/study/calendar/?week=2026-10-19`: the user's sessions for that week.

Run `python manage.py migrate` to create the study tables. Sessions can be
entered through Django admin while the separate automatic-generation story
(#41) is pending. No generated or example sessions are added by migrations.
Locking, rescheduling, completion, and deletion remain separate stories.

## Friends (#16, #17, #18)

The React sidebar links to **Friends** (`/app/friends`). Add a classmate by
their NYU email to send a friend request; they see it under "Friend requests"
and can accept or decline. You can cancel a request you sent while it's still
pending. If you send a request to someone who already sent you one, the two
requests are reconciled automatically and you become friends immediately,
instead of ending up with two pending requests waiting on each other.

A friend request can't be sent to yourself, to an email with no SemesterPilot
account, to someone you're already friends with, or a second time while an
earlier request between the same two people is still pending. A declined
request doesn't block trying again later.

Every person shown on the Friends page — a request's sender/recipient, or a
friend — shows their profile photo (see "Profile pictures" below) when
they've set one, falling back to an initial the same way the sidebar does.

API endpoints (session authentication and CSRF protection apply):

- `GET /api/social/friends/`: current friends, plus pending requests split
  into `received_requests` and `sent_requests`. Each person's record includes
  `profile_picture` (a URL, or `null` if they haven't set one).
- `POST /api/social/friends/requests/`: send a request; body:
  `{"email": "friend@nyu.edu"}`. Returns the new pending request (201), or the
  now-accepted request (200) if this reconciled a request already sent the
  other way.
- `PATCH /api/social/friends/requests/<id>/`: the recipient accepts or
  declines; body: `{"status": "accepted"}` or `{"status": "declined"}`.
- `DELETE /api/social/friends/requests/<id>/`: cancel or remove, depending on
  the request's status. Pending: only the original sender can cancel it.
  Accepted: either person in the friendship can remove it — see "Removing a
  friend" below. Already-declined requests can't be deleted this way (400).

Run `python manage.py migrate` to create the friend request table. Blocking
and messaging remain separate stories.

## Removing a friend (#19)

Each entry in "Your friends" has a **Remove** button; it asks you to confirm
before anything happens. Either person in the friendship can remove it, not
just whoever originally sent the request. Removing a friend doesn't delete
either account — there's no message history or other data tied to the
friendship to lose.

Under the hood this reuses the same `FriendRequest` row and the same
`DELETE /api/social/friends/requests/<id>/` endpoint as cancelling a pending
request (see "Friends (#16)" above): deleting an **accepted** request is
what "removing a friend" means, since the accepted row is the friendship
record itself. After removal, both people are free to send a new friend
request to each other.

## Viewing a friend's profile (#18)

Clicking a friend's name or photo in "Your friends" opens their profile —
their name, email, bio, and photo, minus anything they've hidden under Privacy (falling back to an initial, same as
everywhere else). The link lives at `/friends/<friendshipId>`, keyed by the
friendship itself rather than the other person's user id, so it only ever
resolves for an actual, current friendship.

`GET /api/social/friends/<friendshipId>/` backs this: it 404s for anyone who
isn't one of the two people in that friendship, for a friendship that's
still pending or was declined, and for one that's since been removed — the
same privacy pattern used elsewhere in this app, and the same error page a
stale or broken link produces.

**Note on #16/#17/#18's "search or identify by username" acceptance
criteria**: this app has no username concept a person ever sets or sees —
`User.username` is only Django's internal field, silently mirrored to each
person's email at signup. Searching or displaying "by username" isn't
buildable as those stories are worded unless the team adds real,
user-chosen usernames as their own feature first; in the meantime, name and
email are the only real identifiers these stories can use.

## Inviting a friend to an NYU event (#25)

On an upcoming event's page, **Invite a friend** lets a student pick one of
their friends and add an optional note. The invite arrives as a message in
their conversation (and counts toward the friend's unread-messages badge),
showing the event's title, time, location and host with a link to the event.
The friend accepts by pressing **Save to calendar** on the invite, which puts
the event on their own calendar. Sending an invite also saves the event to
the inviter's calendar, since they're going.

`POST /api/events/<eventId>/invite/` takes `friend_id` and an optional
`note`. It only works for confirmed events that haven't started (400
otherwise), and only for accepted friends: anyone else is a 404, as for
sharing a food post (#22). If the event is later cancelled the invite says
so; if it disappears, the invite says it is no longer available.

## Privacy settings (#31)

Students choose what other students can see about them from the **Privacy** section at the top of **Account settings** (click **Edit privacy** to open the switches). Three things can be hidden independently: **email address**, **bio**, and **profile photo**. Everything is visible by default, which is how the app behaved before this existed. A student's **name is always visible**, so friends and friend requests can still tell who is who.

- Settings are stored on the user (`show_email`, `show_bio`, `show_profile_picture`, migration `accounts/0004_user_privacy_settings`) and saved with `PUT /api/profile/privacy/`. A field left out of the request keeps its current value, and anything that isn't a real `true`/`false` is rejected with a 400 rather than guessed at.
- The settings are applied on the server in `apps/social/views.py` (`_user_summary`), the one place that builds what another student sees: friends list, friend requests (sent and received), friend profile, and the chat header. A hidden email, bio or photo is never sent to the other student's browser, so it can't be seen by inspecting the response.
- If a student has no name and hides their email, others see them as "SemesterPilot student" (also in message sender names) instead of falling back to the hidden email.
- Because that would leave a nameless student unrecognizable, the Privacy section shows a note linking to Edit profile whenever the email is hidden and no name is set.
- Hiding something only affects what *other* students see. The student still sees their own email, bio and photo everywhere, and the stored values are untouched, so switching a setting back on restores them.
- Friend requests are still sent by typing an email address, so hiding your email does not stop someone who already knows it from finding you. This is about what the app *shows*, not about making an account unfindable.

## Friends going to an NYU event (#27)

A friend is "going" to an event when they have saved it to their calendar
(Save to calendar is the app's RSVP; Engage's own RSVPs aren't in its public
feed). An event's page lists the friends going, each linked to their profile
with a Message link, and each card in the event list shows "2 friends going".
The **Friends going** filter shows only events at least one friend saved.

Only accepted friends with active accounts count, and you never appear in
your own list. A student can leave themselves out of every friend's list
with **Show friends the events I'm going to** under Privacy (on by default,
like the other privacy settings); names and photos still follow each friend's
other privacy choices. `GET /api/events/<eventId>/` includes `friends_going`,
`GET /api/events/` includes `friends_going_count` per event and accepts
`friends=true`.

## Event recommendations (#33)

**Recommended for you** at the top of the Events page shows up to six upcoming
events you haven't saved yet, each with the reason it was picked ("Because
you're interested in Arts", or "Similar to events you've saved"). Use
**Choose interests** / **Edit interests** to pick up to 20 of the NYU Engage
categories on upcoming events.

Events are ranked by how many of their categories you picked as interests,
then by how many match categories of events you've saved before, then by
friends going (#27), then soonest first. Cancelled, past and already-saved
events are never recommended. With no interests and no saved events, the
section asks you to choose some interests.

`GET`/`PUT /api/events/interests/` reads or replaces your interests
(`{"categories": [...]}`, names from `available`). `GET
/api/events/recommended/` returns `recommendations` (event payloads plus
`reason` and `matched_interests`), `interests` and `needs_interests`.

## Notification settings (#37)

Students choose what they get from the **Notifications** section of **Account settings** (click **Edit notifications**). Everything shows up inside SemesterPilot; the app sends no email or phone notifications.

| Setting | What it controls | Choices |
| --- | --- | --- |
| Study session reminders | Dashboard reminder before a study session | on/off; 15 min, 30 min, 1 hour (default), 2 hours ahead |
| Assignment and exam reminders | Dashboard reminder for work that is due soon | on/off; 6, 24 (default), 48, 72 hours ahead |
| Friend request alerts | Count on **Friends** in the sidebar: requests waiting for you, plus requests you sent that were accepted since you last opened Friends (declines never alert) | on/off |
| New message alerts | Count on **Messages** in the sidebar and next to each friend who wrote | on/off |

Everything defaults to on, so nothing changes for existing students except the new alerts appearing.

- Stored on the user (`accounts/0005_user_notification_preferences`, `accounts/0006_user_deadline_and_social_alerts`), read and saved with `GET`/`PUT /api/profile/notifications/`, which also returns the allowed lead times as `options` so the screen never hard-codes them. A setting left out of a `PUT` keeps its current value; anything that isn't a real boolean, or a lead time outside the list, is rejected with a 400 and nothing is saved.
- The dashboard's `study_reminders` and `deadline_reminders` lists follow the signed-in student's own settings: empty when off, otherwise items inside their window. Overdue and completed work is never a reminder (the dashboard already counts overdue work). One student's settings never change another's.
- `GET /api/social/alerts/` returns the pending friend-request count and unread-message counts that drive the sidebar badges; an alert that is turned off reads as zero. The conversation list (`GET /api/social/friends/`) also carries `unread_messages` per friend.
- Messages now record when they were read (`social/0006_directmessage_read_at`; existing messages are marked read). Opening a conversation reads the messages the friend sent you, whether or not message alerts are on. Messages from someone who is no longer a friend are not counted.
- Accepted requests are tracked with `FriendRequest.response_seen_at` (`social/0007_friendrequest_response_seen_at`; existing requests are marked seen). `GET /api/social/friends/` marks each friend with `is_new`, and the Friends page calls `POST /api/social/friends/seen/` once it has shown them, which clears the count. Loading the Messages list does not clear it.
- The sidebar refreshes on navigation, every 30 seconds, when the student switches back to the tab, and straight after reading a conversation, answering a request or opening Friends. Dismissing a dashboard reminder is local to the browser and never changes the assignment or exam.

## Importing an Albert class schedule

Download the Class Calendar (.ics) from Albert and use **Import from Albert**
on the dashboard to review course matches and add class meetings to the study
calendar. If Albert abbreviates a course name, choose its existing course or
add a new one. Upload a fresh full-term export to refresh imported meetings.
Existing courses, coursework, availability, and study sessions are preserved.

## Food posts (#46)

The React sidebar links to **Community** (`/app/community`), the start of the
community food feed (E5). Share a restaurant or food place with a required name
and description, plus an optional cuisine, location, and 1–5 rating. A new post
appears at the top of the feed as soon as it's submitted. Every post belongs to
the account that created it: the API always takes the author from the session,
never from the request body. Photos on posts will reuse the profile-picture
upload setup in a follow-up; browsing and filtering the feed is #47.

API endpoints (session authentication and CSRF protection apply):

- `GET /api/social/posts/`: every student's posts, newest first, each with its
  author's name, email, and `profile_picture`.
- `POST /api/social/posts/`: create a post; body:
  `{"place_name": "Joe's Pizza", "description": "Grab a plain slice.",
  "location": "7 Carmine St", "cuisine": "Pizza", "rating": 5}`. Only
  `place_name` and `description` are required; `rating` may be `null`. Returns
  the new post (201), or field errors (400).

Run `python manage.py migrate` to create the food post table.

## Assignment deadlines

Assignments require a title and deadline date and time; descriptions are optional.
Deadlines are entered and displayed in Eastern time, as labeled on the form and assignment
lists. Past deadlines are accepted. New assignments start as Incomplete.

Run `python manage.py migrate` after updating to apply the assignment schema changes.
Existing deadlines retain their stored instant; existing assignments
without a deadline remain readable. New submissions must include a deadline.

Exams can be deleted from the course page (**Delete** icon next to the exam, with a
confirmation). Deleting an exam also removes the study sessions planned for it; the course
and its other exams and assignments are unaffected (`DELETE /api/exams/<id>/`, owner only).

## Account deactivation and deletion (#36)

Open **Account settings** from the sidebar (`/app/settings/account`). Both
actions require the current password and a typed confirmation. Cancel clears
the confirmation form without sending a request.

- **Deactivate:** type `DEACTIVATE`. The account is disabled and signed out;
  courses, assignments, exams, availability, and study sessions are retained. An administrator must enable
  the user's **Active** flag in Django admin before they can sign in again.
  The password stays the same, but old sessions and reset links are invalidated.
- **Delete:** type `DELETE`. The account and its courses, assignments, exams,
  availability, and study sessions are permanently removed. Other students'
  accounts, coursework, and study data are unaffected.

Session-authenticated API endpoints are `POST /api/account/deactivate/` and
`DELETE /api/account/`. Both require CSRF protection and a JSON body with
`current_password` and `confirmation`. They always operate on the signed-in
account; request data cannot select another user. No database migration is
needed: deactivation uses Django's existing `is_active` flag.

## Managing student accounts (#54)

Administrators manage accounts from Django admin at `/admin/` (sign in with an
administrator account; create the first one with `python manage.py createsuperuser`).
Open **Accounts → Users**.

- **Find accounts:** the list shows email, name, role, status, number of courses, join date and last sign-in, newest first. Search by email, first name or last name. Filter by active/deactivated, role, last sign-in (never, within 30 days, over 30 days ago) and join date.
- **Correct details:** an administrator can edit a student's email, name and bio. An email follows the same rules as sign-up (NYU address, not already used, stored in lower case), and the student's username moves with it so they can sign in with the corrected address.
- **Deactivate or reactivate:** untick or tick **Active** on the account, or select several in the list and use the bulk actions. Deactivating blocks sign-in and signs the student out but keeps all of their data; reactivating restores access with the same password. This is also how students who chose **Deactivate account** (#36) get back in.
- **Reset a password:** passwords are never shown or set by an administrator. Use **Send password reset email**; the student gets the usual reset link and chooses their own password. Deactivated accounts are skipped (reactivate first), and a mail failure shows a warning instead of an error page.
- **Delete:** deleting an account shows everything that will be removed with it and asks for confirmation. It removes the student's courses, assignments, exams, study sessions and messages.
- **Safety rules:** an administrator cannot deactivate or delete the account they are signed in with. Staff who are not superusers only see and manage students, never other administrators. Accounts cannot be created here (students sign up themselves), and role and permission settings are not editable here.
- **Audit trail:** every edit, deactivation, reactivation, reset email and deletion is recorded in the account's **History** (who, what, when).

No database migration is needed. How administrator access is granted and revoked is covered next (#60).

## Managing administrator access (#60)

There are two levels of administrator. **Super administrators** can do everything, including deciding who else is an administrator; create the first one with `python manage.py createsuperuser`. **Administrators** can sign in to `/admin/` and manage student accounts (the section above) and nothing else: they cannot see other administrators or change anyone's access. Students and signed-out visitors cannot open the admin at all.

Super administrators manage access from **Accounts → Users**:

- **View administrators:** the list's **role** column shows Super administrator, Administrator or Student. Quick links above the list (**All accounts**, **Students**, **Administrators**, **Super administrators**) show how many there are of each and open that list; the **role** filter in the sidebar does the same. Other administrators see neither, since they only ever see students.
- **Grant access:** select one or more students and choose **Grant administrator access**. The account must be active; deactivated accounts are skipped with a message (reactivate them first). The account becomes staff and joins the **Administrators** group, which holds only the permissions to view, edit and delete student accounts. The group is kept in sync every time, so it can't drift. An account someone marked as staff by other means (for example in the shell) gets the same permissions when granted.
- **Revoke access:** select administrators and choose **Revoke administrator access**. It takes effect on that person's very next click, even if they are signed in. Their student account and data are untouched, and they can be granted access again later.
- **Safety rules:** only an active super administrator sees or can run these actions (they are refused for everyone else even if sent directly). Super administrators are never changed here, so at least one always remains, and nobody can revoke their own access.
- **Audit trail:** every grant and revoke is recorded in the account's **History**. Access lives on the account in the database, so it stays after refreshing, signing out, or signing in again.

No database migration is needed.

## Removing inappropriate content (#57)

Administrators remove community posts and comments that break the guidelines from the Django admin (**Social > Food posts** and **Social > Post comments**). They can also get there from the reported-content queue (**Social > Content reports**): each report shows whether its content is still visible, removed, or hidden because its post was removed, and links to "Review and remove".

- **Remove:** select posts or comments and choose "Remove selected ...", or open one and click "Remove post" / "Remove comment". A confirmation page lists what will be removed and requires a reason (up to 300 characters); nothing is removed until it is confirmed.
- **Community visibility:** a removed post disappears from the feed, its page, saved lists, likes, reports and shares (a shared card shows "no longer available"). A removed comment disappears from its post and from the post's comment count. Nothing is deleted, so either can be restored with "Restore selected ..." / "Restore post" / "Restore comment". Removing a post hides its comments too. The author cannot delete or edit a removed post, so the record stays.
- **Record:** each post or comment stores who removed it, when and why, and its History in the admin lists every removal and restore.
- **The author is told:** for 30 days after a removal, the author sees a notice on the Food feed naming the post or comment and the reason the administrator gave (only the author sees it, and it goes away if the content is restored). The reason is therefore written for the author to read.
- **Reports:** removing a post or comment marks its open reports as reviewed (by the administrator who removed it) and says so in each report's History. Restoring does not reopen them; use "Reopen" if needed (#56).
- **Who can:** only active administrators holding the `remove_foodpost` / `remove_postcomment` permission. The Administrators group gets both automatically, and existing groups are updated after `migrate`. Students cannot remove anyone's content, and posts and comments cannot be edited or deleted in the admin.

Run `python manage.py migrate` to add the removal fields.

## Reviewing reported content (#56)

Students report posts and comments from the community (#67). Administrators review them in the Django admin under **Social > Content reports**.

- **The queue:** every report lists the reported post or comment, who wrote it, the reason, who reported it, how many students reported the same content, its review status (Open or Reviewed) and whether the content is still visible or was removed. Open reports come first, then the newest. Filter by review status, post or comment, reason and date; search by reporter, author or text.
- **A report's page** shows the reason and the reporter's details, the full post or comment (a comment shows the post it is on), who posted it, and links to "View on site" (the community page) and "Review in admin" (the content's own admin page). Administrators who can remove content also get a "Remove this post/comment" button (#57).
- **Mark as reviewed:** select reports and choose "Mark selected reports as reviewed", or use the button on a report's page. It records who reviewed it and when, and is written to the report's History. "Reopen" undoes it. Reviewing never changes or hides the content, and students never see review status. Removing the content (#57) also closes its open reports. A comment on a removed post shows "Hidden (post removed)".
- **Who can:** only active administrators. Viewing needs `view_contentreport` and marking needs `review_contentreport`; the Administrators group holds both (existing groups are updated after `migrate`). Students cannot see reports. Reports cannot be added, edited or deleted in the admin.

Run `python manage.py migrate` to add the review fields.

## Platform activity (#59)

Administrators see basic platform activity at **Platform activity** on the admin home page (`/admin/activity/`). It is grouped into categories, and each one links to the matching admin list:

- **Users:** student accounts (active, deactivated, joined and signed in during the period, never signed in). Super administrators also see how many administrator accounts there are.
- **Posts** and **Comments:** how many students can see, how many were posted in the period, and how many administrators removed (#57).
- **Reports:** open, open on posts and comments, how old the oldest open report is, reviewed, new in the period, and the period's reports by reason (#56). Open reports and reports waiting 7 days or more are marked "needs attention".

Pick the last 7, 30 or 90 days at the top. The page shows counts only, never what students wrote.

- **Who can:** a category appears only for administrators who may already view that data in the admin (`view_user`, `view_foodpost`, `view_postcomment`, `view_contentreport`). The Administrators group has all four, so it sees everything. Staff with none of them get "permission denied".
- **Students:** they cannot open it; the admin sends them to its sign-in page like every other admin URL. The page is read-only.

## Managing community content (#58)

Administrators view and manage what students can see under **Social > Food posts** and **Social > Post comments**, newest first. Removing content is described under "Removing inappropriate content" (#57).

- **View:** each row shows the author, when it was posted, how many times students reported it, and its status: Visible, Removed, or Hidden (a deactivated account, or for a comment its post was removed). A post's row also shows how many comments it has and links to them, and a post's or comment's own page shows the full text.
- **Search:** posts by place, description, cuisine, location or author (name or email); comments by text, post or author.
- **Filter:** status (visible to students, hidden, removed), reported or never reported, cuisine and rating (posts), and date, plus the date browser above the list. Filters and search combine.
- **Remove or restore:** select what you found and use the actions, or open one; the change shows for students right away.
- **Who can:** viewing needs `view_foodpost` / `view_postcomment` and removing needs `remove_foodpost` / `remove_postcomment`. The Administrators group has all four. Students cannot open these pages, and the lists show only what the admin already could.

No database migration is needed.

## Platform settings (#55)

Administrators manage platform-wide settings in the Django admin under **Accounts > Platform settings**. Today there is one group, the **announcement banner**: a message (up to 300 characters) shown at the top of every page for every signed-in student, in an Information or Warning style.

- **View and update:** the page lists the settings, and **Save** applies them. A message is required to turn the announcement on. Turning it off keeps the message so it can be shown again later.
- **Confirmation:** every save says exactly what changed (for example "announcement turned on, announcement message updated"), or says nothing changed. The page also shows whether the announcement is currently showing, and who made the last change and when. Each change is in the settings' **History** too.
- **Persistence:** settings are stored in the database, so they stay in effect after refreshing, signing out or deploying. Students see a new or removed announcement the next time they open a page.
- **Who can:** only administrators holding `view_platformsettings` (see the page) and `change_platformsettings` (update it). The Administrators group gets both automatically, and existing groups are updated after `migrate`. Staff who can only view see the page read-only. Students cannot open the admin page, and the only thing they can read is the announcement itself (`GET /api/announcement/`, sign-in required, read-only); they never see who changed it or when.

Run `python manage.py migrate` to add the settings table.

## Database

Defaults to SQLite, no setup required. To use Postgres instead (e.g. for AWS RDS), set these in `.env`:

```
DATABASE_ENGINE=postgresql
DATABASE_NAME=...
DATABASE_USER=...
DATABASE_PASSWORD=...
DATABASE_HOST=...
DATABASE_PORT=5432
```

## Password reset

Signup is restricted to `@nyu.edu` email addresses. Students can reset a forgotten
password from the login page ("Forgot your password?"); the reset link expires
after 3 days and can only be used once.

By default, reset emails print to the `runserver` console instead of actually
sending (no setup needed for local dev). To send real emails, set these in `.env`:

```
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_HOST_USER=...
EMAIL_HOST_PASSWORD=...
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=noreply@semesterpilot.app
```

## Profile pictures

Students can upload a profile picture from `/profile` (JPG, PNG, or GIF, max 2MB,
enforced by `MAX_PROFILE_PICTURE_SIZE` in `config/settings.py`).

**Local dev (and the test suite): unchanged, local disk.** With no
`AWS_STORAGE_BUCKET_NAME` env var set, files are stored under `MEDIA_ROOT`
(`media/`, gitignored) and served from `MEDIA_URL` (`/media/`) by Django's dev
server when `DEBUG=True`. This is also what the test suite uses — nothing about
testing or local dev changes with the S3 support described below.

**Staging/prod: S3-ready, but still needs real infrastructure set up.**
Use the [private S3 deployment checklist](docs/s3-media-deployment.md) to configure buckets, EB instance-role IAM permissions, and acceptance tests. Keep the bucket private: the S3-backed storage emits time-limited signed URLs rather than publicly readable object URLs.
Elastic Beanstalk's app servers have ephemeral, non-shared local disks, so local
storage would lose every uploaded picture on the next deploy, or not show it on
a different instance behind the load balancer. The app code now supports S3 via
`django-storages` — setting `AWS_STORAGE_BUCKET_NAME` (plus optionally
`AWS_S3_REGION_NAME`, default `us-east-1`) in `config/settings.py` switches
`STORAGES['default']` to S3 automatically, no code change needed. AWS
credentials are deliberately **not** hardcoded in Django settings: boto3
resolves them via its normal credential chain. **Environment access keys take
precedence over the EC2 instance role**, so avoid setting `AWS_ACCESS_KEY_ID`
and `AWS_SECRET_ACCESS_KEY` in EB properties; use the instance role instead.

What *isn't* done, and can't be from code alone: an actual S3 bucket and IAM
role/policy need to exist in AWS and `AWS_STORAGE_BUCKET_NAME` must be set
in the applicable EB environment. Use a properly scoped EC2 instance role
rather than embedding static AWS keys in environment properties. Flagging this the same way the SMTP setup was flagged for
password reset: it's an infrastructure/ops task for whoever manages the EB
environments and AWS account, not something this app's code alone can finish.

**Missing photos never show as broken images (#175).** Wherever a profile photo is shown
(sidebar, profile page, friends, messages, community feed and comments), the app falls back to
the student's initial if the image can't be loaded. Until S3 is configured, production refuses
new uploads with a clear message (see above); `/media/` is not served by the app in production.

**Also fixed:** EB's default nginx config caps uploads at 1MB, below our 2MB
app-level limit, which would reject a valid upload before it even reached
Django. `.platform/nginx/conf.d/upload_size.conf` raises nginx's own limit to
3MB so the app's own size-limit error (not a generic nginx 413) is what a user
sees for an oversized file. On Amazon Linux 2023, nginx overrides must live
under `.platform/nginx/`; files written into `/etc/nginx` by `.ebextensions`
don't survive EB's proxy setup on deploy.

## Project structure

Each feature lives in its own app under `apps/`, registered in `config/settings.py`:

```
apps/
  accounts/      # user model and signup validation
  api/           # session-authenticated JSON endpoints
  coursework/    # course and assignment domain logic
  study/         # availability and study-session scheduling
  social/        # friend requests, the friends list, and food posts
config/          # project settings, root URLs
templates/       # minimal Django shell that mounts React
frontend/        # React single-page app
static/frontend/ # production bundle generated by Vite
```

The browser UI lives in `frontend/src`. Django serves the JSON API from
`apps/api` and hosts the production React bundle under `/app/`. Django forms
provide server-side validation for API writes; UI rendering stays in React.
The root URL opens the React application.

## Workflow

1. Branch off `develop`: `feature/<issue-number>-<short-name>`
2. Commit, push, open a PR into `develop`
3. Get it reviewed by a teammate before merging (per our Definition of Done)

## Deployment (AWS Elastic Beanstalk)

Two environments: `develop` → **staging**, `main` → **production**.

| Environment | Branch | EB environment name |
|---|---|---|
| Staging | `develop` | `semesterpilot-staging` |
| Production | `main` | `semesterpilot-prod` |

Config lives in `.ebextensions/01_django.config` (runs `migrate` and `collectstatic` on each deploy). Static files, including the committed React production bundle, are served by WhiteNoise. Run `npm run build` after frontend changes and commit the updated `static/frontend` output.

Each environment needs these environment properties (EB console → Configuration → Updates, monitoring, and logging → Environment properties):

```
DJANGO_SECRET_KEY=<long random string, different per environment>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=<env-url>.elasticbeanstalk.com
DJANGO_CSRF_TRUSTED_ORIGINS=http://<env-url>.elasticbeanstalk.com
DATABASE_ENGINE=postgresql
DATABASE_NAME=... DATABASE_USER=... DATABASE_PASSWORD=... DATABASE_HOST=... DATABASE_PORT=5432
```

With `DJANGO_DEBUG=False` the app refuses to start unless `DJANGO_SECRET_KEY` and all of the Postgres `DATABASE_*` vars are set, so a misconfigured environment fails the deploy instead of silently using SQLite. The RDS connection uses `sslmode=require` (override with `DATABASE_SSLMODE` for a local Postgres without SSL). HTTPS settings (SSL redirect, secure cookies, HSTS) are off until an environment has a certificate; then set `DJANGO_SECURE_HTTPS=True`.

Both environments are single-instance (`eb create --single`), so there's no load balancer health check hitting the instance IP. If we ever switch to a load-balanced environment, ALLOWED_HOSTS will need the instance's private IP or a health-check exemption.

Deploy:

```bash
pip install awsebcli
eb init                       # once: Python 3.13 (Amazon Linux 2023), region us-east-2 (Ohio; our account is limited to this region)
git checkout develop && eb deploy semesterpilot-staging
git checkout main    && eb deploy semesterpilot-prod
```


### Study session controls (#42, #43)

On the study calendar, **Lock** preserves a session's time during future schedule
regeneration; **Unlock** makes it replaceable again. Locked sessions have a badge
and a distinct border. **Reschedule** opens start/end fields in Eastern time. Saving
outside availability or over another session shows warnings first; **Move anyway**
confirms that specific move, while **Cancel** leaves it unchanged. Editing either
field clears the previous warning confirmation. A manual move keeps the lock state.

Run `python manage.py migrate` after pulling to add `StudySession.is_locked`.
`PATCH /api/study/sessions/<id>/` accepts `is_locked` or both `starts_at` and
`ends_at`, with `confirm_warnings: true` to override current scheduling warnings.
Only the signed-in owner's sessions can be changed; writes require CSRF protection.

**Integration with #41:** automatic generation is a separate, still-open story.
`apps.study.services.replace_unlocked_sessions(user, starts_at, ends_at, candidates)`
is the tested persistence boundary for that generator. Plan around existing locked
sessions and pass new, unsaved `StudySession` instances. The helper preserves locked
sessions and other accounts' sessions, replaces only unlocked sessions fully inside
the planning window, and rejects candidates that overlap preserved sessions or each
other. Session edits, availability updates, and this helper serialize writes using
the same account-row lock. Jane's generator must call this helper (or provide the
same guarantees); end-to-end generation integration remains to be checked in #41.


The generator can use `preserved_sessions(user, starts_at, ends_at)` from
`apps.study.services` to obtain the exact queryset of sessions the replacement
helper keeps: locked sessions, sessions crossing either window boundary, and
sessions outside the window. Both helpers share that selection, so planning and
replacement cannot drift. Hold `lock_study_account(user)` within one
`transaction.atomic()` block while reading preserved sessions, planning, and
calling `replace_unlocked_sessions` to serialize against availability/session edits.
