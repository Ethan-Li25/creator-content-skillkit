"""飞书知识库写入：Markdown → Wiki 页面（docx）。

依赖 lark-cli（需已 `lark-cli auth login` 用户身份）。空间与父页面一律按名称解析，
不硬编码 ID；同名页面先删旧再新建，保证一个标题只留一份。

对外接口：
  resolve_space(name)                      → space_id
  resolve_node(space_id, title, parent)    → node_token（找不到返回 None）
  upload_markdown(path, space_name, parent_title=None) → node_token
"""

import json
import os
import subprocess
import tempfile

CLI = "lark-cli"
DEFAULT_SPACE_NAME = "逐字稿原文库"


def _run(args, cwd=None, timeout=180):
    try:
        p = subprocess.run([CLI, *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=cwd, timeout=timeout)
    except FileNotFoundError:
        raise RuntimeError("找不到 lark-cli，请先安装并执行 `lark-cli auth login`")
    if p.returncode != 0:
        raise RuntimeError("lark-cli %s 失败：%s" % (args[0], (p.stderr or p.stdout)[:300]))
    try:
        data = json.loads(p.stdout)
    except Exception:
        raise RuntimeError("lark-cli 返回非 JSON：%s" % (p.stdout or p.stderr)[:300])
    if not data.get("ok"):
        raise RuntimeError("lark-cli 调用失败：%s" % json.dumps(data.get("error") or data, ensure_ascii=False)[:300])
    return data.get("data") or {}


def resolve_space(name):
    """按名称取知识空间 ID。"""
    spaces = _run(["wiki", "spaces", "list", "--as", "user"]).get("items") or []
    for s in spaces:
        if s.get("name") == name:
            return s["space_id"]
    raise RuntimeError("找不到飞书知识库「%s」，请先在飞书创建该知识空间" % name)


def list_nodes(space_id, parent_token=None):
    args = ["wiki", "+node-list", "--space-id", space_id, "--as", "user", "--page-size", "50"]
    if parent_token:
        args += ["--parent-node-token", parent_token]
    return _run(args).get("nodes") or []


def resolve_node(space_id, title, parent_token=None):
    """按标题找页面 node_token；不存在返回 None。"""
    for n in list_nodes(space_id, parent_token):
        if n.get("title") == title:
            return n["node_token"]
    return None


def upload_markdown(path, space_name=DEFAULT_SPACE_NAME, parent_title=None):
    """把 Markdown 写入飞书知识库页面，返回 node_token。

    - 页面标题 = 文件名去掉 .md
    - 正文首个 H1 强制改写为页面标题（飞书要求 H1 与页面标题一致）
    - 已存在同名页面先删除，再新建
    """
    title = os.path.splitext(os.path.basename(path))[0]
    space_id = resolve_space(space_name)

    parent_token = None
    if parent_title:
        parent_token = resolve_node(space_id, parent_title)
        if not parent_token:
            raise RuntimeError("知识库「%s」下找不到父页面「%s」" % (space_name, parent_title))

    old = resolve_node(space_id, title, parent_token)
    if old:
        _run(["wiki", "+node-delete", "--node-token", old, "--obj-type", "wiki", "--as", "user", "--yes"],
             timeout=300)

    args = ["wiki", "+node-create", "--space-id", space_id, "--title", title, "--obj-type", "docx", "--as", "user"]
    if parent_token:
        args += ["--parent-node-token", parent_token]
    node = _run(args)
    obj_token = node["obj_token"]

    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.read().splitlines()
    if lines and lines[0].startswith("# "):
        lines[0] = "# " + title
    body = "\n".join(lines)

    with tempfile.TemporaryDirectory() as td:
        tmp = os.path.join(td, "doc.md")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        _run(["docs", "+update", "--doc", obj_token, "--command", "overwrite",
              "--doc-format", "markdown", "--content", "@doc.md", "--as", "user"], cwd=td)

    return node["node_token"]


__all__ = ["DEFAULT_SPACE_NAME", "resolve_space", "resolve_node", "list_nodes", "upload_markdown"]
