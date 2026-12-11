import { useEffect, useState } from "react";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ExperimentsService from "src/features/experiments/ExperimentsService";

export interface ExperimentVariant {
  /** The user's variant, or the fallback while loading, or when the experiment is not configured or failed. */
  variant: string;
  /** True until the variant is known. Wait for it before rendering UI that differs per variant, to avoid flicker. */
  isLoading: boolean;
}

/**
 * The user's variant of an experiment, for the active session.
 *
 * @param experimentKey - The experiment, as configured in the backend.
 * @param fallbackVariant - What to render when the experiment is not configured, or the variants cannot be loaded.
 */
export function useExperimentVariant(experimentKey: string, fallbackVariant: string): ExperimentVariant {
  const sessionId = UserPreferencesStateService.getInstance().getActiveSessionId();
  // the inputs a variant was loaded for, so a variant is never shown for other inputs
  const inputs = JSON.stringify([experimentKey, fallbackVariant, sessionId]);
  const [loaded, setLoaded] = useState<{ inputs: string; variant: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    ExperimentsService.getInstance()
      .getAssignments(sessionId)
      .then((assignments) => {
        if (!cancelled) {
          setLoaded({ inputs, variant: assignments[experimentKey]?.variant ?? fallbackVariant });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [inputs, experimentKey, fallbackVariant, sessionId]);

  if (loaded?.inputs !== inputs) {
    return { variant: fallbackVariant, isLoading: true };
  }
  return { variant: loaded.variant, isLoading: false };
}
