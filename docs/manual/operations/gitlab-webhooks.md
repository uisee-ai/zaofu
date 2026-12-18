# GitLab issue webhooks

In **Settings → Integrations**, connect the GitLab HTTPS origin and choose the
project under issue sources. Expand **Mappings and webhook**. Enter a unique
credential for this binding, preview the source, and confirm the binding.
Use the resulting endpoint as the GitLab project webhook URL and select issue events.
Use a trusted HTTPS endpoint and keep TLS verification enabled.

## Choose the credential

- On GitLab versions that support [signing tokens](https://docs.gitlab.com/user/project/integrations/webhooks/#signing-tokens),
  enter the entire GitLab-generated `whsec_` value in the webhook secret field.
  ZaoFu verifies the Standard Webhooks HMAC over the message ID, timestamp and
  unmodified request bytes. Keep both clocks synchronized within five minutes.
  A signing binding requires a valid signature even if a secret header is also sent.
- For secret-token delivery, configure the same unique random secret of at least
  24 characters in ZaoFu and GitLab. Reserve the `whsec_` prefix for signing tokens.
  Preserve the `X-Gitlab-Token` header through the reverse proxy.
- Existing bindings keep their authentication method. To change methods, enter a
  new credential, save the binding, and replace the webhook URL in GitLab.
  Editing filters alone keeps the current credential and URL.

## Verify delivery

Update one test issue. A successful POST returns a receipt and schedules a refresh
from the configured GitLab API. Replaying identical bytes against the same binding
returns the same receipt while it is retained. Check the issue title and the latest
successful synchronization in the workbench.

The project ID must match the binding. When present, a single
`X-Gitlab-Instance` must match the configured HTTPS origin. An empty, repeated
or incorrect header fails the check. For older instances that omit this header,
`project.web_url` must match the configured site and bound project path,
including any parent groups and non-default port. After a project rename or move,
refresh the connection and rebind the source if the recorded path has changed.
Preserve original headers and payloads. Never inject a fixed instance header to
override a rejection.

A 403 response indicates an unavailable binding, invalid authentication or a source
mismatch. Inspect the delivery details without copying secrets into diagnostics.
The regular polling interval remains available when no webhook is configured.
