<!-- Notes for the person who files this. Everything below the ISSUE BODY line is the issue. -->

- **Repository:** `buildingSMART/IFC4.x-development`
- **Title:** IFC2X3 TC1: IfcServiceLifeFactor.WR31 reads ObjectType, which the entity does not have
- **Status:** ready to file. A search for `IfcServiceLifeFactor` in the buildingSMART organisation on 2026-12-28 found nothing.
- **Choice of repository:** `buildingSMART/IFC` is archived, so nothing can be filed there. This one is for IFC4.x, so the maintainers may move the issue.
- **Sources:** `scoreboard/errata/E7-service-life-factor.md`, `scoreboard/reproducers/A2-service-life-factor.ifc`

Command, from the root of this repository (bash):

```sh
gh issue create --repo buildingSMART/IFC4.x-development \
  --title 'IFC2X3 TC1: IfcServiceLifeFactor.WR31 reads ObjectType, which the entity does not have' \
  --body-file <(sed '1,/^<!-- ISSUE BODY -->$/d' standards/upstream-issues/01-buildingsmart-ifc2x3-e7-service-life-factor.md)
```

<!-- ISSUE BODY -->
`IfcServiceLifeFactor.WR31` in IFC2X3 TC1 refers to `SELF\IfcObject.ObjectType`. `IfcServiceLifeFactor` is not a subtype of `IfcObject`, and neither it nor any of its supertypes has an attribute `ObjectType`.

I know that IFC2X3 is no longer maintained and that IFC4 removed the entity. A note in a list of known errors would be enough, so that validators can treat the rule in the same way.

### Published text

[`IFC2X3_TC1.exp`](https://standards.buildingsmart.org/IFC/RELEASE/IFC2x3/TC1/EXPRESS/IFC2X3_TC1.exp), lines 7001 to 7010 (SHA-256 of the file `bf89eda341bccec041df37dffb79f0b8d4e3d5411d07541560d05bf69d53fc3a`):

```express
ENTITY IfcServiceLifeFactor
 SUBTYPE OF (IfcPropertySetDefinition);
	PredefinedType : IfcServiceLifeFactorTypeEnum;
	UpperValue : OPTIONAL IfcMeasureValue;
	MostUsedValue : IfcMeasureValue;
	LowerValue : OPTIONAL IfcMeasureValue;
 WHERE
	WR31 : NOT(PredefinedType = IfcServiceLifeFactorTypeEnum.USERDEFINED)
             OR EXISTS(SELF\IfcObject.ObjectType);
END_ENTITY;
```

### Why this is an error

The supertypes are `IfcPropertySetDefinition`, `IfcPropertyDefinition` and `IfcRoot`. A group reference (ISO 10303-11, 12.7.4) selects the part of an instance that a given entity in its supertype graph declares. `IfcObject` is not in that graph, so the reference is not valid EXPRESS.

The rule has no usable result for `PredefinedType = USERDEFINED`, and no model can satisfy it by supplying a value. Other values of `PredefinedType` are not affected.

### Example

```
ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('ViewDefinition [CoordinationView]'),'2;1');
FILE_NAME('service-life-factor.ifc','2026-12-28T00:00:00',('conformance-vectors'),(''),'','','');
FILE_SCHEMA(('IFC2X3'));
ENDSEC;
DATA;
#1=IFCPERSON($,'a',$,$,$,$,$,$);
#2=IFCORGANIZATION($,'o',$,$,$);
#3=IFCPERSONANDORGANIZATION(#1,#2,$);
#4=IFCAPPLICATION(#2,'1','app','app');
#5=IFCOWNERHISTORY(#3,#4,$,.ADDED.,$,$,$,0);
#6=IFCSERVICELIFEFACTOR('0000000000000000000006',#5,$,$,.USERDEFINED.,$,IFCRATIOMEASURE(1.),$);
ENDSEC;
END-ISO-10303-21;
```

IfcOpenShell 0.9.0.post1 (`python -m ifcopenshell.validate --rules FILE`) treats the missing attribute as absent and reports `IfcServiceLifeFactor.WR31` as violated on `#6`. With a predefined type other than `USERDEFINED` it reports nothing.

### Possible corrections

1. Delete WR31.
2. Or refer to an attribute that the entity inherits:

```diff
-             OR EXISTS(SELF\IfcObject.ObjectType);
+             OR EXISTS(SELF\IfcRoot.Description);
```

The second changes what the rule asks for, so it depends on the original intent. If the published file stays as it is, a note that WR31 should not be evaluated would also solve the problem.
