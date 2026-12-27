import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { WebHTVIntegration, webHtvAddressHint, webHtvLoopbackUrl, webHtvSafeError } from "./WebHTVIntegration";

describe("WebHTVIntegration", () => {
  it("shows WebHTV PC guidance, both real launch paths, read-only MCP separation, and available roles", () => {
    const markup = renderToStaticMarkup(<WebHTVIntegration
      serviceBaseUrl="" serviceConnected onTestConnection={vi.fn(async () => ({ authRequired: true, personaNames: ["小影", "阿澈"] }))}
    />);
    expect(markup).toContain("WebHTV PC 联动");
    expect(markup).toContain("WebHTV 设置 → 偏好 → 影伴陪看");
    expect(markup).toContain("播放器右键 → AI 陪看 → 影伴陪看");
    expect(markup).toContain("只读 MCP 为可选工具扩展");
    expect(webHtvLoopbackUrl("", "http://127.0.0.1:8765")).toBe("http://127.0.0.1:8765");
  });

  it.each([
    ["http://192.168.1.8:8765", null],
    ["http://127.0.0.2:8765", null],
    ["http://127.1.2.3:8765", null],
    ["http://[::1]:8765", null],
    ["http://localhost:8765", null],
    ["http://127.0.0.1:8765/cine", null],
    ["http://127.0.0.1:8765/?x=1", null],
    ["http://u:p@127.0.0.1:8765", null],
    ["https://127.0.0.1:8765", null],
    ["https://cine.example.test", null],
    ["http://127.0.0.1:9000", "http://127.0.0.1:9000"],
    ["", null],
  ] as const)("only offers a PC-local numeric loopback for %s", (baseUrl, expected) => {
    expect(webHtvLoopbackUrl(baseUrl)).toBe(expected);
  });

  it("identifies the connected service auth status and keeps diagnostic failures truthful", () => {
    const connected = renderToStaticMarkup(<WebHTVIntegration serviceBaseUrl="" serviceConnected authRequired />);
    const disconnected = renderToStaticMarkup(<WebHTVIntegration serviceBaseUrl="" serviceConnected={false} authRequired={false} />);
    const remote = renderToStaticMarkup(<WebHTVIntegration serviceBaseUrl="https://cine.example.test" serviceConnected />);
    expect(connected).toContain("影伴服务已连接 · 需要影伴 Token");
    expect(disconnected).toContain("未连接影伴服务；自检会失败，不能代表在线。");
    expect(remote).toContain("当前地址不是 http 数字环回地址");
    expect(remote).not.toContain("复制地址");
    expect(webHtvAddressHint("http://localhost:8765")).toContain("127.0.0.1:<端口>");
    expect(webHtvSafeError()).not.toMatch(/token|bearer|127\.0\.0\.1/i);
  });
});
