"""Write ``src/varda/standard.json``: the terms standard vocabularies have.

``V912`` reads it, to say that ``geo:lat`` or ``schema:latitood`` doesn't
exist. Run this when a vocabulary has a new version, or for a newer rdflib:

    python scripts/standard_names.py

rdflib, which comes with the ``linkml`` extra, has the names of most of them.
Two of its lists are of an older version, so what the newer one added is here,
read from the address beside it. Names are only ever added to rdflib's: one too
many leaves a mistake unsaid, and one too few calls a good term wrong.

``complete`` is false for a vocabulary that gets new terms while its address
stays the same. Of those, a name that isn't in the list may be a new one.
"""

from __future__ import annotations

import json
import pathlib

from rdflib import namespace

OUT = pathlib.Path(__file__).resolve().parents[1] / "src/varda/standard.json"

#: Prefix, title, whether the list is all there will be.
VOCABULARIES = (
    ("RDF", "RDF", True),
    ("RDFS", "RDF Schema", True),
    ("OWL", "OWL", True),
    ("XSD", "XML Schema", True),
    ("SKOS", "SKOS", True),
    ("DCTERMS", "Dublin Core Terms", True),
    ("DC", "Dublin Core 1.1", True),
    ("SDO", "schema.org", False),
    ("FOAF", "FOAF", True),
    ("PROV", "PROV", True),
    ("DCAT", "DCAT", True),
    ("TIME", "OWL-Time", False),
    ("GEO", "GeoSPARQL", True),
)

ADDED = {
    # The first four can't be names in Python, so rdflib leaves them out. The
    # rest is 14.0 to 30.1, https://schema.org/docs/releases.html
    "SDO": """
        3DModel True False yield
        actionProcess AdultOrientedEnumeration agentInteractionStatistic
        aggregateElement asin Audiology AuthenticateAction
        authorizedRepresentative bed Certification certificationRating
        checkoutPageURLTemplate colorSwatch companyRegistration
        ConferenceEvent consumerNotice Cooperative courseLength courseSchedule
        Credential data DeclarationOfConformity DigitalPlatformEnumeration
        DigitalProductPassport digitalSourceType displayLocation
        eligibleWithSupplier EnvironmentalProductDeclaration Error errorCode
        extendedAddress financialAidEligible FinancialIncentive
        fulfillmentType FulfillmentTypeEnumeration funding gameEdition
        hasAdultConsideration hasDigitalProductPassport hasGS1DigitalLink
        hasMemberProgram hasParticipationOffer hasShippingService
        hasSponsorshipOffer hasStore hasTierBenefit hasTiers importer
        incentiveAmount IncentiveQualifiedExpenseType IncentiveStatus
        incentiveStatus IncentiveType incentiveType incentivizedItem
        incomeLimit IndividualPhysician InstantaneousEvent
        IPTCDigitalSourceEnumeration iso6523Code isOftenBoughtWith isStoreOn
        isTierOf itemPopularity jobDuration KeepProduct legalAddress
        legalRepresentative legislationAmends legislationCommences
        legislationCorrects legislationCountersignedBy
        legislationDateOfApplicability legislationEnsuresImplementationOf
        legislationRepeals lifeEvent LoginAction MadeToOrder
        MaximumRetailPrice MemberProgram MemberProgramTier minimumOrderValue
        numItems observationPeriod occupancy OnlineBusiness OnlineMarketplace
        OnlineStore OperatingSystem Ophthalmology orderPercentage orderValue
        owner PerformingArtsEvent PhysiciansOffice PlayGameAction
        PoliticalParty program pronouns purchasePriceLimit PurchaseType
        purchaseType qualifiedExpense recycledContentPercentage referee
        RegularPrice Reserved ResetPasswordAction returnPolicyCountry
        RuntimePlatform runtimePlatform SearchRescueOrganization
        seasonalOverride SequentialArt ServicePeriod ShippingConditions
        shippingConditions shippingOrigin ShippingService skills source
        specification StatisticalVariable StrikethroughPrice
        substanceOfConcern Syllabus syllabusSections TextObject
        TierBenefitEnumeration timestamp totalHistoricalEnrollment
        TrainedAlgorithmicMediaDigitalSource tripOrigin usNPI VacationRental
        validForMemberTier valueGroup weightPercentage wordCount
    """,
    # DCAT 3, https://www.w3.org/ns/dcat3.ttl
    "DCAT": """
        DatasetSeries first hasCurrentVersion hasVersion inCatalog inSeries
        isDistributionOf isVersionOf last next nextVersion prev previousVersion
        resource seriesMember version
    """,
    # GeoSPARQL 1.1, https://www.opengis.net/ont/geosparql
    "GEO": """
        FeatureCollection GeometryCollection SpatialObjectCollection asDGGS
        asGeoJSON asKML dggsLiteral geoJSONLiteral hasArea hasBoundingBox
        hasCentroid hasDefaultGeometry hasLength hasMetricArea hasMetricLength
        hasMetricPerimeterLength hasMetricSize hasMetricSpatialAccuracy
        hasMetricSpatialResolution hasMetricVolume hasPerimeterLength hasSize
        hasSpatialAccuracy hasSpatialResolution hasVolume kmlLiteral
    """,
}


def names(prefix: str) -> list[str]:
    """List the local names of a vocabulary, sorted."""
    found = getattr(namespace, prefix)
    known = {n for n in vars(found)["__annotations__"] if n[0] != "_"}
    known |= {str(n) for n in vars(found).get("_extras", [])}
    return sorted(known | set(ADDED.get(prefix, "").split()))


def main() -> None:
    """Write the file."""
    held = {
        str(getattr(namespace, prefix)._NS): {  # noqa: SLF001 - its address
            "title": title,
            "complete": complete,
            "names": " ".join(names(prefix)),
        }
        for prefix, title, complete in VOCABULARIES
    }
    text = json.dumps(held, indent=1, ensure_ascii=False)
    OUT.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}, {len(text) / 1000:.0f} KB")


if __name__ == "__main__":
    main()
