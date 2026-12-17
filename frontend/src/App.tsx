import { EnvironmentGlass } from "./EnvironmentGlass";
import { useAppearance } from "./settings/useAppearance";
import { NavigationRail } from "./workspace/NavigationRail";
import { ErrorBanner, Loading } from "./workspace/WorkspaceFeedback";
import { WorkspaceView } from "./workspace/WorkspaceView";
import { useNavigation } from "./workspace/useNavigation";
import { useWorkspaceDirectory } from "./workspace/useWorkspaceDirectory";

export default function App() {
  const directory = useWorkspaceDirectory();
  const appearance = useAppearance();
  const navigation = useNavigation();
  const { scope, loading, error, setError } = directory;

  return (
    <div className={`app page-${navigation.page}`}>
      <div className="environment" aria-hidden="true" />
      {document.documentElement.dataset.glassMode === "compat" ? (
        <div className="compat-scene" aria-hidden="true" />
      ) : (
        <EnvironmentGlass environment={appearance.environment} />
      )}
      <NavigationRail
        page={navigation.page}
        setPage={navigation.navigate}
        showSettings={navigation.showSettings}
      />
      {scope ? (
        <WorkspaceView
          key={scope.id}
          scope={scope}
          navigation={navigation}
          appearance={appearance}
          directory={directory}
        />
      ) : (
        <main className="main">
          <ErrorBanner error={error} dismiss={() => setError("")} />
          {loading ? (
            <Loading />
          ) : (
            <div className="loading">
              <button
                className="primary"
                onClick={() => window.location.reload()}
              >
                重试
              </button>
            </div>
          )}
        </main>
      )}
    </div>
  );
}
