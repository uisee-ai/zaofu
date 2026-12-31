import { useUiPreferences } from "../../app/UiPreferences";

export function ProjectInitOnboarding({ result }: { result: Record<string, unknown> }) {
  const { t } = useUiPreferences();
  const suggestion = typeof result.setup_suggestion === "string" ? result.setup_suggestion : "";
  const hookLine = result.git_hook === "installed"
    ? t("Git pre-commit hook installed to protect runtime state and check large staged changes.")
    : result.git_hook === "exists"
      ? t("Existing Git pre-commit hook left unchanged.")
      : result.git_hook === "no-git"
        ? t("Skipped the pre-commit hook because this is not a Git repository.")
        : result.git_hook === "skipped" ? t("Skipped Git pre-commit hook installation.") : "";
  return (
    <div data-testid="project-init-onboarding">
      {hookLine && <div>{hookLine}</div>}
      {suggestion && (
        <details>
          <summary>{t("Dependencies detected. Consider adding project.scripts.setup to zf.yaml.")}</summary>
          <pre>{`project:\n  scripts:\n    setup: ${suggestion}`}</pre>
          {t("This command runs automatically when a worktree is created.")}
        </details>
      )}
    </div>
  );
}
