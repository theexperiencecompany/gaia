export const REAL_TASKS_PATH = "/dev/tasks/real";

export const PARITY_PATH = `${REAL_TASKS_PATH}/parity`;

/** A link to a task on the real Tasks page: that user's list, with the task open. */
export const realTaskHref = (userIndex: number, taskId: string) =>
  `${REAL_TASKS_PATH}?user=${userIndex}&task=${taskId}`;
