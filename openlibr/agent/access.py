"""Stage-scoped read and operation enforcement boundary.

There is no separate enforcement type in this module. The implemented points
are ``bootstrap.validateWorkflowResources`` / ``createWorkflowExecutor`` for
protected-root and material checks, ``harness.exec.environment`` for sandbox
projections and state-parent checks, and
``workflows.controller.WorkflowController.query`` / ``_experienceVisible`` for
stage-filtered current and historical reads. This module remains a documentation
pointer only.
"""
