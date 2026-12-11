"""Privacy guard: work, costs and out paths must not sit inside any git worktree.

The implementation lives in mcqreport.private_path (design #139 D11); this module re-exports the same objects.
"""

from mcqreport.private_path import in_git_worktree, private_location, real_path

__all__ = ["in_git_worktree", "private_location", "real_path"]
