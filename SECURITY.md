# Security and privacy

## Running ClipForge

The API assumes a trusted local user. Bind both processes to loopback, use one backend worker and keep the API off shared networks. Do not expose the development servers through a public tunnel. A client with API access can request downloads, consume provider quota and use connected channels.

Use your own OAuth client and API key. Keep `.env` and `.secrets/` readable only by your account. On macOS or Linux, use `chmod 600 .env` and `chmod 700 .secrets` after creating them. Tokens and upload history are local files. Treat backups of these directories as sensitive.

Use trusted source URLs and review what will be sent to [external services](README.md#data-and-permissions). Cached media, transcripts, metadata drafts, logos and logs can reveal personal information. Check the channel and video before submitting an upload. If completion is uncertain, verify it in YouTube Studio first.

## Reporting a problem

For a sensitive vulnerability, use **Security → Report a vulnerability** on the GitHub repository if available. If private reporting is unavailable, open an issue requesting a private contact channel without disclosing technical details. Include the affected commit, impact and a minimal sanitized reproduction only in private correspondence.

Never post tokens, OAuth callback URLs, private material or full configuration files. If a credential was exposed, revoke or rotate it at the provider promptly. Removing a file from the current branch leaves earlier versions in Git history.
