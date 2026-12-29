{#- Datasets are named fitflow_<custom schema>; the target schema prefix is ignored. -#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        fitflow_{{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
