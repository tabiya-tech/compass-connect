/** The variant a user (or session) gets in one experiment, as the backend assigned it. */
export interface ExperimentAssignment {
  variant: string;
  /** False when the user got the default variant without taking part in the experiment. */
  in_experiment: boolean;
}

/** The user's assignment in every configured experiment, by experiment key. */
export type ExperimentAssignments = Record<string, ExperimentAssignment>;
