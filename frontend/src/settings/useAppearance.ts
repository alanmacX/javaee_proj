import { useEffect, useState } from "react";

export function useAppearance() {
  const [theme, setTheme] = useState(
    () => localStorage.getItem("folio.theme") || "system",
  );
  const [environment, setEnvironment] = useState(() =>
    localStorage.getItem("folio.environment") === "corridor"
      ? "corridor"
      : "meeting",
  );

  useEffect(() => {
    localStorage.setItem("folio.theme", theme);
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        theme === "system" ? (media.matches ? "dark" : "light") : theme;
    };
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem("folio.environment", environment);
    document.documentElement.dataset.environment = environment;
  }, [environment]);

  return { theme, setTheme, environment, setEnvironment };
}
