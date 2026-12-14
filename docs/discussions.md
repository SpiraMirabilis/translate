# Public discussions and moderator accounts

The **Discussion** link opens `/library/discussions`. General, Requests and Site Issues share one index. Requests is a conversation category. The existing novel recommendation form remains available for submissions to the translation queue.

Guests keep their browser identity, private email and four-character fingerprint across book, chapter and discussion posts. The same Turnstile configuration, trust, posting limits, bans and moderation queue apply. A guest's name or fingerprint does not establish an account identity. Only a server-issued **Moderator** badge identifies a moderator.

## Book forums

Every public book with comments enabled has a **Book forum** link beside **Comments** on its detail page. The same link in the chapter comment composer opens a new tab so the reader can keep a draft. The existing book and chapter comments stay separate.

The forum at `/library/discussions?book_id=ID` shows only that book’s topics. **All topics** includes them with a link to their book forum. The site-wide categories stay separate, and there is no directory of books on the board. Making a book private or disabling comments hides its forum and topics until it is enabled again. Deleting a book removes its forum posts.

## Provision a moderator

1. On the private admin site open **Comments → Moderators**. Enter the public display name and private notification email, then choose **Add moderator**.
2. Save the generated sign-in key in a password manager before dismissing it. Deliver the key privately. The key can be reused until rotated or disabled. The application stores its digest and cannot display it again.
3. On the public site choose **Moderator sign in** on the board or in the comments panel. Paste the key. Check the name shown above the composer before posting.
4. Choose **Sign out** to return to the original browser guest identity. Previous guest posts remain associated with that guest identity.

Provisioning reserves the moderator's display name immediately, including for disabled accounts. Guests must choose a different name for new posts even if they previously used it or supply a different email. Matching ignores case, extra whitespace, Unicode compatibility variants and invisible formatting characters. Existing posts keep their original names.

**Rotate key** signs out all devices and issues a replacement. **Disable** revokes the key and all sessions. Reactivating issues a new key. Existing posts keep their original author badge. Sessions expire after 14 days. Moderator access is independent of the private admin login. Use HTTPS on both sites, keep the admin host private, and configure the trusted proxy and forwarded scheme for HTTPS deployments.

## Moderate a conversation

- Use **Remove** beside a public post to hide its contents behind a placeholder. Moderators can edit their own posts. Removing an opening post hides the title and preserves visible replies. Topics with no remaining visible content disappear.
- **Comments → Deleted** retains the body and topic title for admins after soft deletion. **Restore and approve** republishes the post. Earlier deletions that overwrote the text with `[removed]` have no original text to restore. Hard deletion permanently removes the record.
- Pin a topic or lock replies in any forum. Site-wide topics can also change category. **Move thread** transfers a reply and its descendants to another topic by topic ID. **Split thread** uses that reply as the opening post of a new topic in the same category or book forum. Post links and notification links follow moved replies.
- Use **Comments → Discussion Board only** in admin for the moderation queue. Approvals, bans, permanent deletion and account provisioning stay in admin.
- Replies are nested with up to five levels. The board shows 25 topics per page. A topic shows 50 replies per page plus its opening post and any ancestors needed for context.

## Deployment

Deploy the frontend and both backend processes together. Back up the database before startup. Migration 49 extends comments with a topic reference and allows book-independent posts. SQLite rebuilds the comments table, so allow room for a copy and its indexes. Migration 50 creates community accounts and sessions. Migration 51 repairs early category schemas. Migration 52 associates topics with books and leaves existing topics on the site-wide board. No moderators are created automatically. Public-library availability gates both the board and public account endpoints. Keep the existing Turnstile and reply email settings.

## Future reader registration design

Open registration is intentionally absent. If reader accounts become necessary, introduce a reader role and an explicit registration setting, disabled by default. Add email verification with single-use expiring links, Turnstile, rate limits and account recovery. New registrations must always start as readers. Reserve moderator provisioning and role changes for private administration.

Reuse the account and session tables, server-side author resolution and comment account IDs. Separate reader trust and CAPTCHA rules from moderator privileges before allowing reader sessions. Keep browser guests during transition. Require an authenticated account, verification of the original email and proof of possession of the corresponding guest identity for an explicit post claim. Never merge posts by matching a display name, email or fingerprint alone. Preserve the historical display name, moderation state and role snapshot. If accounts later become mandatory, gate all new comment and discussion writes together while preserving public reads.
