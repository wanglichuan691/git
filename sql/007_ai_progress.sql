-- TinyDrive AI 任务进度与取消（v1 补全）
-- progress：0~100，由 Python 逐文件回调推进；canceled 状态复用 status 列。

ALTER TABLE ai_tasks ADD COLUMN progress INT UNSIGNED NOT NULL DEFAULT 0;
