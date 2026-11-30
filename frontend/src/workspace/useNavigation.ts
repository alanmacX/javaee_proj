import { useEffect, useState } from "react";
import type { Page, SettingsSection } from "./NavigationRail";

export function useNavigation() {
  const [page, setPage] = useState<Page>("agent");
  const [settingsSection, setSettingsSection] =
    useState<SettingsSection>("appearance");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(
    () => localStorage.getItem("folio.sidebarCollapsed") === "true",
  );
  const [narrowScreen, setNarrowScreen] = useState(
    () => window.matchMedia("(max-width: 700px)").matches,
  );
  useEffect(() => {
    const media = window.matchMedia("(max-width: 700px)");
    const update = () => {
      setNarrowScreen(media.matches);
      setSidebarOpen(false);
    };
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    localStorage.setItem("folio.sidebarCollapsed", String(sidebarCollapsed));
  }, [sidebarCollapsed]);

  function navigate(page: Page) {
    setPage(page);
    setSidebarOpen(false);
  }

  function showSettings(section: SettingsSection) {
    setSettingsSection(section);
    navigate("settings");
  }

  return {
    page,
    navigate,
    settingsSection,
    showSettings,
    setSettingsSection,
    narrowScreen,
    sidebarOpen,
    setSidebarOpen,
    sidebarCollapsed,
    setSidebarCollapsed,
  };
}
