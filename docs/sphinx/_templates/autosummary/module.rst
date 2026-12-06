{#
  Page template for every module and subpackage of the package.
  Used automatically by autosummary (it overrides Sphinx's default template).
  Layout: module docstring, summary table, submodules, full reference.
  Rubrics (not sections) keep the sidebar showing only module names.
#}
{{ fullname | escape | underline }}

.. automodule:: {{ fullname }}

{% set members = attributes + classes + exceptions + functions %}
{% if members %}
.. rubric:: Summary

.. autosummary::
   :nosignatures:
{% for item in members %}
   {{ item }}
{%- endfor %}
{% endif %}

{% if modules %}
.. rubric:: Subpackages and modules

.. autosummary::
   :toctree:
   :recursive:
{% for item in modules %}
   {{ item }}
{%- endfor %}
{% endif %}

{% if members %}
.. rubric:: Reference
{% for item in attributes %}
.. autodata:: {{ item }}
{% endfor %}
{% for item in classes %}
.. autoclass:: {{ item }}
   :members:
   :show-inheritance:
{% endfor %}
{% for item in exceptions %}
.. autoexception:: {{ item }}
   :members:
   :show-inheritance:
{% endfor %}
{% for item in functions %}
.. autofunction:: {{ item }}
{% endfor %}
{% endif %}
