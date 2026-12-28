# E7: `IfcServiceLifeFactor.WR31` reads an attribute the entity does not have

**Upstream status:** one search of the buildingSMART organisation on GitHub found no report. That does not prove that there is none. IFC4 no longer has the entity.

| Schema | Line |
| --- | ---: |
| IFC2X3 TC1 | 7009 |

## Published text

```express
ENTITY IfcServiceLifeFactor
 SUBTYPE OF (IfcPropertySetDefinition);
 ...
 WHERE
   WR31 : NOT(PredefinedType = IfcServiceLifeFactorTypeEnum.USERDEFINED)
          OR EXISTS(SELF\IfcObject.ObjectType);
```

## Effect

`IfcServiceLifeFactor` is not an `IfcObject`, and `IfcPropertySetDefinition` has no `ObjectType`. The group reference is not valid EXPRESS. No `USERDEFINED` factor can satisfy the rule. Factors with another type are not affected.

## Suggested correction

Delete WR31, or require `IfcRoot.Description` for user-defined factors. IFC2X3 is no longer maintained, so an entry in the list of known errors is enough.

## Witness

[`service-life-factor.ifc`](../cases/errata/service-life-factor.ifc). ifcopenshell reports a violation on `#6`. rattle-ifc lists the clause as not compiled (`K IFCSERVICELIFEFACTOR.WR31`) and gives no verdict. [`service-life-factor-predefined.ifc`](../cases/errata/service-life-factor-predefined.ifc) passes in both.
