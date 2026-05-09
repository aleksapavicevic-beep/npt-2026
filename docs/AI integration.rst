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

The task generator lets an administrator describe a programming problem in
plain text and receive a ready-to-use task. CMS asks the AI provider to produce
a reference solution and a matching input generator, verifies that they are
compatible, and then offers a preview before anything is saved to the database.

The feature is accessible from the Admin Web Server under
:guilabel:`Tasks → Generate task from description`.

Filling in the form
-------------------

The generation form collects the following fields:

``Task internal name``
  A unique, lowercase identifier used throughout CMS (for example
  ``odd_number``). Only lowercase letters, digits, and underscores are
  accepted. This field is required.

``Task title``
  A human-readable display name shown in the contest interface. If left empty,
  CMS uses the internal name as the title.

``Programming language``
  The language in which participants are expected to submit. The generator and
  reference solution are produced in the same language. Supported values are
  ``C``, ``C++``, ``Python``, and ``Java``.

``Problem description``
  A free-text description of the problem. The more precise the description, the
  better the generated code. Include the input format, output format,
  constraints, and any special rules. The description is also converted to a
  PDF and stored as the task statement.

After filling in the fields, click :guilabel:`Generate input generator and
solution` to start the generation.

Generation
----------

CMS sends the problem description to the configured AI provider in two steps.
First it generates a reference solution; then it generates an input generator,
using the solution as additional context so the two are compatible.

After generation, CMS immediately runs the generator against the solution with
a single test case. If that run fails and the error appears to come from the
generator, CMS asks the AI provider to repair the generator automatically. This
repair loop runs at most twice. A repaired generator that produces the same
source as the previous attempt, or an empty response, stops the loop early.

When generation is complete, the page shows the input generator and the
reference solution in syntax-highlighted editors. Both can be edited by hand
before the task is saved.

Preview
-------

To check the generated code before creating a task, set :guilabel:`Number of
examples` (between 1 and 10; default 3) and click :guilabel:`Play`. CMS runs
the generator with different random seeds and passes each result through the
solution, then displays a table of input/output pairs.

If the generator or solution fails during preview, the page shows the execution
error below the editors instead of a table. The code can be corrected in the
editor and the preview re-run as many times as needed without creating any
database records.

Creating the task
-----------------

Once the preview looks correct, click :guilabel:`Create task`. CMS performs
the following steps:

* checks that a task with the given internal name does not already exist;

* creates a ``Task`` record and a ``Dataset`` named *Generated dataset*, with
  the ``Batch`` task type, ``Sum`` scoring (100 points total), and autojudging
  enabled;

* converts the problem description to a PDF and stores it as the task
  statement;

* stores the input generator and the reference solution as task attachments
  (``input_generator.pdf`` and ``solution.pdf``);

* stores the previewed input/output pairs as test cases in the dataset.

If no preview has been run yet, CMS generates the test cases automatically
before saving. If that run fails entirely, the page shows an error and no task
is created. If only some test cases can be saved, CMS creates the task and
shows a notification with the count of saved test cases.

After a successful save, CMS redirects to the task detail page where the
submission format, scoring parameters, time and memory limits, and all other
task settings can be adjusted.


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
