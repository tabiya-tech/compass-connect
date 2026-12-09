import { useEffect, useState } from "react";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ABTestingService from "src/abTesting/ABTestingService";

export interface ABTestArm {
  /** The user's arm, or the fallback while loading, or when the A/B test is not configured or failed. */
  arm: string;
  /** True until the arm is known. Wait for it before rendering UI that differs per arm, to avoid flicker. */
  isLoading: boolean;
}

/**
 * The user's arm of an A/B test, for the active session.
 *
 * @param abTestKey - The A/B test, as configured in the backend.
 * @param fallbackArm - What to render when the A/B test is not configured, or the arms cannot be loaded.
 */
export function useABTestArm(abTestKey: string, fallbackArm: string): ABTestArm {
  const sessionId = UserPreferencesStateService.getInstance().getActiveSessionId();
  // the inputs an arm was loaded for, so an arm is never shown for other inputs
  const inputs = JSON.stringify([abTestKey, fallbackArm, sessionId]);
  const [loaded, setLoaded] = useState<{ inputs: string; arm: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    ABTestingService.getInstance()
      .getAssignments(sessionId)
      .then((assignments) => {
        if (!cancelled) {
          setLoaded({ inputs, arm: assignments[abTestKey]?.arm ?? fallbackArm });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [inputs, abTestKey, fallbackArm, sessionId]);

  if (loaded?.inputs !== inputs) {
    return { arm: fallbackArm, isLoading: true };
  }
  return { arm: loaded.arm, isLoading: false };
}
