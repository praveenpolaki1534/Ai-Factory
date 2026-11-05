"""Git workspaces for agents (03 §9, 08 §A15, 09 SC-11).

``WorkspaceService`` is the only code that writes to workspace git. ``paths`` holds the path
policy every tool call goes through; ``files`` the bounded file operations (read, list, search,
write_new, apply_patch, move, delete) on a worktree.
"""
