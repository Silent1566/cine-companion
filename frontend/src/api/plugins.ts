import { ApiError, buildAuthHeaders, type InstalledPlugin, type PluginCatalogItem } from "./client";
import { useAppStore } from "../stores/appStore";

export interface PluginOffer extends PluginCatalogItem {
  compatible?: boolean;
  compatibility_error?: string;
  digest?: string;
  update_available?: boolean;
}

type ReviewedSource = { zip: File } | { local_dir: string } | { catalog_id: string; digest: string };

// Only called after explicit confirmation of this particular package.
export async function applyReviewedPlugin(source: ReviewedSource, updateId?: string): Promise<InstalledPlugin> {
  const { baseUrl, token } = useAppStore.getState();
  const headers = new Headers(buildAuthHeaders(token));
  let path: string;
  let body: FormData | string;
  if ("zip" in source) {
    path = "upload?trusted=true";
    body = new FormData();
    body.append("file", source.zip);
  } else {
    path = updateId ? `${encodeURIComponent(updateId)}/update` : "install";
    headers.set("Content-Type", "application/json");
    body = JSON.stringify({ ...source, trusted: true });
  }
  const response = await fetch(`${baseUrl}/api/v1/plugins/${path}`, { method: "POST", headers, body, redirect: "error" });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const message = typeof data?.detail === "string" ? data.detail : `插件请求失败（${response.status}）`;
    throw new ApiError(message, response.status);
  }
  return response.json();
}
