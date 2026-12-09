/** The arm a user (or session) gets in one A/B test, as the backend assigned it. */
export interface ABTestAssignment {
  arm: string;
  /** False when the user got the default arm without taking part in the A/B test. */
  in_ab_test: boolean;
}

/** The user's assignment in every configured A/B test, by A/B test key. */
export type ABTestAssignments = Record<string, ABTestAssignment>;
