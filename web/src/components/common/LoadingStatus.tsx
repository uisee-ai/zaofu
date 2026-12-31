import { useEffect, useState } from "react";
import { useUiPreferences } from "../../app/UiPreferences";

// Avoid flashing a placeholder for cached routes and short requests.
export function LoadingStatus({ children }: { children?: string }) {
  const { t } = useUiPreferences();
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setVisible(true), 500);
    return () => window.clearTimeout(timer);
  }, []);
  return visible ? <small className="muted" role="status">{children ?? t("Loading…")}</small> : null;
}
