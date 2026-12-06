import json

import pytest

from conftest import ROOT

jsonschema = pytest.importorskip("jsonschema")
NAMES = ["motion-spec", "brand-profile", "storyboard", "project-manifest", "template-params"]


def load(p):
    return json.loads(p.read_text())


@pytest.mark.parametrize("name", NAMES)
def test_example_validates(name):
    schema = load(ROOT / f"schemas/{name}.schema.json")
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.Draft202012Validator(schema).validate(load(ROOT / f"schemas/examples/{name}.example.json"))


def test_motion_spec_rejects_leaf_without_evidence():
    schema = load(ROOT / "schemas/motion-spec.schema.json")
    spec = load(ROOT / "schemas/examples/motion-spec.example.json")
    del spec["scenes"][0]["elements"][0]["entry"]["ease"]["src"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(spec, schema, cls=jsonschema.Draft202012Validator)


def test_motion_spec_rejects_bad_ease():
    schema = load(ROOT / "schemas/motion-spec.schema.json")
    spec = load(ROOT / "schemas/examples/motion-spec.example.json")
    spec["scenes"][0]["elements"][0]["entry"]["ease"]["v"] = "easeInOutWhatever"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(spec, schema, cls=jsonschema.Draft202012Validator)


def test_brand_profile_rejects_url_logo():
    schema = load(ROOT / "schemas/brand-profile.schema.json")
    bp = load(ROOT / "schemas/examples/brand-profile.example.json")
    bp["logo"]["path"] = "https://cdn.example.com/logo.png"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bp, schema, cls=jsonschema.Draft202012Validator)
