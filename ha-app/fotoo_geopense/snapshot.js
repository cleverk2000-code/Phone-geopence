"use strict";
const input = document.getElementById("snapshot-file");
const button = document.getElementById("snapshot-save");
const result = document.getElementById("snapshot-result");
button.addEventListener("click", async () => {
  const file = input.files[0];
  if (!file || file.size < 512 || file.size > 8 * 1024 * 1024) {
    result.textContent = "8 MiB 이하의 Y700 SQLite 백업 파일을 선택하세요.";
    return;
  }
  button.disabled = true;
  result.textContent = "파일을 검사하고 있습니다.";
  try {
    const response = await fetch("./snapshot", {
      method: "PUT", credentials: "same-origin", redirect: "error",
      headers: {"Content-Type": "application/octet-stream", "X-Fotoo-Snapshot": "3"},
      body: file
    });
    if (response.ok) { location.reload(); return; }
    result.textContent = response.status === 422
      ? "지원되는 Y700 전체 DB가 아니거나 이미 보관한 이전 파일입니다. 기존 백업은 그대로입니다."
      : "백업하지 못했습니다. 기존 백업은 그대로입니다.";
  } catch (_) {
    result.textContent = "연결에 실패했습니다. 페이지를 다시 열어 보관 여부를 확인하세요.";
  } finally { button.disabled = false; }
});
