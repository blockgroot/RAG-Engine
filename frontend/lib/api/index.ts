export { ApiError, API_BASE_URL } from "./client";
export * from "./types";
import { accountApi } from "./account";
import { askFriendApi } from "./askFriend";
import { adminApi } from "./admin";
import { actionsApi } from "./actions";
import { chatApi } from "./chat";
import { workspacesApi } from "./workspaces";
import { reportsApi } from "./reports";
import { chartsApi } from "./charts";

/** Every endpoint, one object: callers write `api.x()` whichever area x is in. */
export const api = {
  ...accountApi,
  ...askFriendApi,
  ...adminApi,
  ...actionsApi,
  ...chatApi,
  ...workspacesApi,
  ...reportsApi,
  ...chartsApi,
};
