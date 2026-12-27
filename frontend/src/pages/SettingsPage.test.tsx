import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SettingsPage } from "./SettingsPage";

describe("SettingsPage WebHTV entry", () => {
  it("renders WebHTV PC integration directly in configuration center", () => {
    const markup = renderToStaticMarkup(<SettingsPage />);
    expect(markup).toContain("WebHTV PC 联动");
    expect(markup).toContain("模型能力与关联");
    expect(markup).toContain("同时用于视觉");
    expect(markup).toContain("WebHTV 设置 → 偏好 → 影伴陪看");
  });
});
