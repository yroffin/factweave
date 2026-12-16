"""A new version of a profile only adds to the previous one (spec: profiles.md, Versions)."""

from factweave.domain.profiles import Profile


def removed_or_changed(old: Profile, new: Profile) -> list[str]:
    """What `new` drops or changes from `old`, one line each; [] when it only adds.

    Entity types keep their description and every attribute unchanged; vocabularies
    keep every value; relation types keep their target and every source; checks and
    method rules are kept as they are.
    """
    problems: list[str] = []
    if new.name != old.name:
        problems.append(f"profile renamed: {old.name} -> {new.name}")
    if new.version <= old.version:
        problems.append(f"version {new.version} is not above {old.version}")
    for vocab in old.vocabularies:
        kept = new.vocabulary(vocab.name)
        if kept is None:
            problems.append(f"vocabularies.{vocab.name}: removed")
            continue
        problems += [
            f"vocabularies.{vocab.name}: value {value!r} removed"
            for value in vocab.values
            if value not in kept.values
        ]
    for entity in old.entity_types:
        kept_entity = new.entity_type(entity.name)
        if kept_entity is None:
            problems.append(f"entity_types.{entity.name}: removed")
            continue
        if kept_entity.description != entity.description:
            problems.append(f"entity_types.{entity.name}.description: changed")
        for attribute in entity.attributes:
            kept_attribute = kept_entity.attribute(attribute.name)
            if kept_attribute is None:
                problems.append(f"entity_types.{entity.name}.{attribute.name}: removed")
            elif kept_attribute != attribute:
                problems.append(f"entity_types.{entity.name}.{attribute.name}: changed")
    for relation in old.relation_types:
        kept_relation = new.relation_type(relation.name)
        if kept_relation is None:
            problems.append(f"relation_types.{relation.name}: removed")
            continue
        if kept_relation.target != relation.target:
            problems.append(f"relation_types.{relation.name}.target: changed")
        problems += [
            f"relation_types.{relation.name}.source: {source} removed"
            for source in relation.sources
            if source not in kept_relation.sources
        ]
    new_checks = {check.id: check for check in new.checks}
    for check in old.checks:
        if check.id not in new_checks:
            problems.append(f"checks.{check.id}: removed")
        elif new_checks[check.id] != check:
            problems.append(f"checks.{check.id}: changed")
    problems += [
        f"method: rule removed or changed: {rule!r}"
        for rule in old.method
        if rule not in new.method
    ]
    return problems
