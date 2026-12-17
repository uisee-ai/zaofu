// Map protocol values at the display boundary. Never translate paths or user input.
export function assistantName(id: string, providers: {id: string; label?: string}[] = []) {
  return providers.find(item => item.id === id)?.label
    || (id === "codex" ? "Codex" : id === "claude-code" ? "Claude Code" : id);
}

export function projectEntryText(value: string, t: (message: string) => string) {
  switch (value) {
    case "Native shell unavailable. Main Agent Ask uses reviewed project files only.": return t("Native shell unavailable. Main Agent Ask uses reviewed project files only.");
    case "Diff test passed.": return t("Diff test passed.");
    case "registered_project_ready": return t("This project is already in your workspace.");
    case "project_ready_not_registered": return t("This project is ready to add.");
    case "config_ready_state_missing": return t("Configuration found. Initialize the project state to continue.");
    case "project_config_missing": return t("No zf.yaml found. Initialize the project to continue.");
    case "config_invalid": return t("Invalid zf.yaml");
    case "config_not_file": return t("The zf.yaml path is not a file.");
    case "root_required": return t("Enter a project path.");
    case "parent_missing": return t("No existing parent directory found.");
    case "parent_not_writable": return t("The parent directory is not writable.");
    case "root_not_directory": return t("The project path is not a directory.");
    case "state_dir_outside_root": return t("The state directory is outside the project.");
    case "state_dir_not_directory": return t("The state path is not a directory.");
    case "state_dir_unreadable": return t("Cannot read the state directory.");
    case "state_dir_partial": return t("The project state is incomplete.");
    case "state_dir_without_config": return t("Existing state requires a valid zf.yaml.");
    case "workspace_registry_invalid": return t("Cannot read the workspace project list.");
    case "root_already_registered": return t("This directory is already in the workspace.");
    case "project_profile_unreadable": return t("Unable to detect the project stack.");
    case "missing or invalid web action token/session": return t("The action token was rejected. Enter a valid token.");
    case "missing or invalid web passcode": return t("Could not unlock the workspace. Check the passcode and try again.");
    case "registered project id is missing": return t("The registered project has no ID.");
    case "project action did not return a project id": return t("The server did not return a project ID.");
    case "project action failed": return t("Project action failed.");
    case "project state is already initialized": return t("Project state is already initialized.");
    case "tmux is not available on PATH; it is required to start this workflow": return t("tmux is missing from PATH. Install it before starting this workflow.");
    default: return value;
  }
}
