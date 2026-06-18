# Pope Tech support ticket — authenticated scan returns 401

> Before sending: confirm "Use Website Authentication" and the scanning-terms checkbox are checked, then re-test. Fill in the two bracketed fields. Password intentionally omitted.

---

**Subject:** Authenticated scan returns 401 (Basic auth configured, account auth enabled)

**Org:** San Francisco State University — `san-francisco-state-university`
**Website:** https://prod.sfsu.edu/ — public ID `e4176814-fff2-4c85-a1fd-d4ab3f74be8b` (HTTP Basic auth)
**Contact:** [your name] — [your Pope Tech account email]

We can't run an authenticated scan on this site. It's behind HTTP Basic auth, we've configured Basic credentials, account-level Website Authentication is enabled, and "Test authentication" passes — but every scan and crawl returns 401 and scans zero pages:

- **Scan:** completes with `status = success` but scans 0 of 1 pages; the page records `status_code = 401`.
- **Crawl:** fails with `ERR-CRWL-999 — "Status code outside acceptable set: 401"`.

The scanner doesn't appear to send the Basic `Authorization` header during scans/crawls, even though the test passes with the same credentials. What additional setting or step is needed to make Basic authenticated scanning work for this website? Happy to provide the credentials through a secure channel.
