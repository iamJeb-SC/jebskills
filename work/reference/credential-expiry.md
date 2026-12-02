Read this when the token proof shows the Azure DevOps credential expired or expiring before the run will likely finish, or when a call fails with `ERROR: The requested resource requires user authentication` from `az boards` or `az repos`, or with a `PolicyUnknown` naming an az failure.

The fix is Jon's: `az logout` then `az login`, in that order, since `az login` alone leaves MSAL replaying the cached token. The gate refuses `az login`, `az logout` and `az account clear` to a run, and no word opens them: a word cannot click a browser prompt, and an interactive command waits rather than fails.

At the gate: report the expiry, say it is expired or will expire before the run likely finishes, ask Jon for `az logout` then `az login`, and stop.

Mid-run: stop. Post the expired-credential ping (the mention anchor in SKILL.md's Pings section) naming the failed call, the expiry, and what is and is not finished; ask Jon in chat for `az logout` then `az login`; and wait. Never run `az login` (device code or not), retry in a loop, switch credential, or carry on with the token-free parts. Leave the record at its phase; the stop gate asks once.
