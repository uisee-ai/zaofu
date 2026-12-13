import { useState, type FormEvent } from "react";
import { storeMainBotSecret } from "../../api/mainBotClient";
import { useUiPreferences } from "../../app/UiPreferences";

export function CredentialSettings({ projectId, writable }: { projectId: string; writable: boolean }) {
  const { t } = useUiPreferences();
  const [ref, setRef] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!writable || busy) return;
    const form = event.currentTarget;
    const name = (form.elements.namedItem("name") as HTMLInputElement).value.trim();
    const secret = form.elements.namedItem("value") as HTMLInputElement;
    const value = secret.value;
    secret.value = "";
    setRef("");
    setError("");
    setBusy(true);
    try {
      const result = await storeMainBotSecret(projectId, { name, value });
      setRef(result.secret_ref);
      form.reset();
    } catch {
      setError(t("Could not save credential."));
    } finally {
      setBusy(false);
    }
  }

  if (!writable) return <p className="settings-description">{t("Saving credentials requires write access.")}</p>;
  return <form className="settings-password-form" onSubmit={save}>
    <p className="settings-description">{t("Save a project credential, then copy its reference to attach it to a message.")}</p>
    <label>{t("Credential name")}<input name="name" required autoComplete="off" disabled={busy} /></label>
    <label>{t("Credential value")}<input type="password" name="value" required autoComplete="off" disabled={busy} /></label>
    {error && <p role="alert">{error}</p>}
    <button className="primary-action" type="submit" disabled={busy}>{t("Save credential")}</button>
    {ref && <label>{t("Credential reference")}<input readOnly value={ref} onFocus={(event) => event.target.select()} /></label>}
  </form>;
}
