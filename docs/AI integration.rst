AI integration
**************

Overview
========

CMS includes optional AI-assisted tools intended to help administrators prepare
and review programming contest tasks. These tools are not required for running a
contest, and CMS continues to work normally when no AI provider is configured.

The current AI integration focuses on three administrative workflows:

* generating a new task from a natural-language description;

* generating additional test cases for an existing task;

* applying optional AI-based requirement checks during grading.

AI-generated content should be treated as a draft. Administrators should review
generated statements, generators, reference solutions, test cases, and grading
rules before using them in a real contest.


Configuration
=============

AI support is configured through the CMS configuration file and, depending on
the provider, environment variables. A deployment can use a configured endpoint
or one of the supported provider API keys.

At a high level, the configuration answers these questions:

* whether AI support is enabled;

* which provider or endpoint CMS should use;

* which model should be requested;

* how long CMS should wait for a provider response.

This section should describe the supported configuration options and show small
examples for local development and production deployments.


Task generation
===============

The task generator helps administrators start from a plain text description of
a problem. CMS can ask the AI provider to generate an input generator and a
reference solution, then preview generated examples before the task is saved.

This section should describe the expected workflow from the Admin Web Server:

* enter the task name, title, programming language, and problem description;

* generate the input generator and solution;

* preview generated examples;

* create the task after reviewing the result.


Test case generation
====================

For an existing task, CMS can generate additional test cases from the task
statement. The generated tests are produced through an AI-created input
generator and checked with a generated reference solution before being stored.

This section should explain where the feature is available in the task page,
what is generated, and what an administrator should verify after the tests are
added.


AI grading
==========

AI grading adds optional requirement checks after the regular CMS scoring step.
It is intended for task-specific structural requirements, such as requiring a
particular approach or technique.

This section should describe:

* how AI grading rules are configured on the task page;

* how rules can be generated from a statement;

* how penalty multipliers affect the regular score;

* when contestants can see AI grading feedback.


Operational notes
=================

AI features depend on external services and should be used carefully in contest
operations. Administrators should plan for provider failures, slow responses,
incorrect generated output, and privacy concerns when sending task statements
or submissions to an AI provider.

This section should collect practical guidance for reviewing generated content,
handling failures, and deciding which AI features are appropriate for a contest.
