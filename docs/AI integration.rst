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

The relevant options live in the ``[ai]`` section of :file:`cms.toml`.
The common fields are:

``enabled``
  Enables AI support explicitly. CMS may still detect an AI provider if an
  endpoint or supported API key is configured.

``provider``
  Selects a built-in provider. Supported values are ``openai`` and
  ``huggingface``.

``endpoint``
  Uses a custom HTTP endpoint instead of a built-in provider.

``api_key``
  Provides a provider key in :file:`cms.toml`. For OpenAI, this can also be
  supplied through ``OPENAI_API_KEY``. For HuggingFace, set
  ``HUGGINGFACE_API_KEY`` in the environment.

``model``
  Selects the model requested from the provider.

``timeout``
  Controls how long CMS waits for a provider response, in seconds.

If ``endpoint`` is set, CMS treats it as a custom provider and sends requests to
that URL. Otherwise, CMS uses the configured built-in provider or detects one
from the available API keys.

For example, an OpenAI-backed setup can be configured as follows:

.. sourcecode:: toml

    [ai]
    enabled = true
    provider = "openai"
    model = "gpt-3.5-turbo"
    timeout = 60.0

with the key provided by the environment:

.. sourcecode:: bash

    export OPENAI_API_KEY="sk-..."

A HuggingFace-backed setup is similar:

.. sourcecode:: toml

    [ai]
    enabled = true
    provider = "huggingface"
    model = "openai/gpt-oss-20b:fastest"
    timeout = 60.0

with:

.. sourcecode:: bash

    export HUGGINGFACE_API_KEY="hf_..."

When using a custom endpoint, configure the endpoint URL directly:

.. sourcecode:: toml

    [ai]
    enabled = true
    endpoint = "https://example.com/cms-ai"
    api_key = "..."
    timeout = 60.0

Do not commit real provider keys to the repository. In production, prefer
environment variables or another secret-management mechanism controlled by the
deployment.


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
