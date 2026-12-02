# Security policy

Please report vulnerabilities privately using GitHub's **Report a vulnerability** button on the repository's
Security tab, not in a public issue. Include steps to reproduce and the impact you expect. We aim to reply
within a week.

This project runs in your own AWS account. Keep your Sanity token and other credentials in the Secrets Manager
secret, and never commit `src/site.json` values you consider sensitive.
