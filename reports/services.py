import io
from datetime import date
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from diagnostics.models import Scan, Diagnosis
from patients.models import Patient


def generate_clinical_pdf(scan_id: int) -> bytes:
    """Generate a clinical report PDF for a single scan/diagnosis."""
    from xml.sax.saxutils import escape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate

    scan = Scan.objects.for_active_patients().select_related("patient", "diagnosis").get(id=scan_id)
    diagnosis = getattr(scan, "diagnosis", None)
    styles = getSampleStyleSheet()
    body = [Paragraph("RespiScan Clinical Report", styles["Title"])]
    fields = [
        ("Patient Name", scan.patient.name),
        ("Patient ID", scan.patient.patient_id),
        ("Age", scan.patient.age),
        ("Gender", scan.patient.gender),
        ("Upload Date", scan.upload_timestamp.strftime("%Y-%m-%d %H:%M")),
        ("Filename", scan.original_filename),
        ("AI Finding", diagnosis.detection_result if diagnosis else "Unavailable"),
        ("Confidence", diagnosis.model_confidence if diagnosis else None),
    ]
    for label, value in fields:
        text = escape(str(value)) if value is not None else "Unavailable"
        body.append(Paragraph(f"<b>{label}:</b> {text}", styles["BodyText"]))
    body.append(Paragraph("Radiologist Notes", styles["Heading2"]))
    notes = diagnosis.radiologist_notes if diagnosis else ""
    if notes:
        body.append(Paragraph("<br/>".join(escape(line) for line in notes.splitlines()), styles["BodyText"]))

    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=letter, title="RespiScan Clinical Report").build(body)
    return buffer.getvalue()


def generate_analytics_pdf(start_date: date, end_date: date, config=None) -> bytes:
    """
    Generate an analytics summary PDF for a given date range.
    Aggregates patient, scan, and diagnosis stats.
    """
    buffer = io.BytesIO()
    p = canvas.Canvas(buffer, pagesize=letter)
    width, height = letter
    y = height - 60

    # Title
    p.setFont("Helvetica-Bold", 18)
    p.drawString(60, y, "RespiScan Analytics Report")
    y -= 30

    p.setFont("Helvetica", 11)
    p.drawString(60, y, f"Period: {start_date.strftime('%B %d, %Y')} — {end_date.strftime('%B %d, %Y')}")
    y -= 10

    # Divider line
    p.setStrokeColor(colors.grey)
    p.line(60, y, width - 60, y)
    y -= 30

    # Compute stats
    total_patients = Patient.objects.filter(is_active=True).count()
    new_patients = Patient.objects.filter(
        is_active=True,
        created_at__date__gte=start_date,
        created_at__date__lte=end_date,
    ).count()

    scans = Scan.objects.for_active_patients().filter(
        upload_timestamp__date__gte=start_date,
        upload_timestamp__date__lte=end_date,
    )

    diagnoses = Diagnosis.objects.filter(
        scan__patient__is_active=True,
        created_at__date__gte=start_date,
        created_at__date__lte=end_date,
    )
    positive = diagnoses.filter(detection_result="Positive").count()
    negative = diagnoses.filter(detection_result="Negative").count()
    pending = diagnoses.filter(detection_result="Pending").count()

    # Section: Summary Statistics
    p.setFont("Helvetica-Bold", 14)
    p.drawString(60, y, "Summary Statistics")
    y -= 25

    p.setFont("Helvetica", 12)
    stats = [
        ("Total Registered Patients", str(total_patients)),
        ("New Patients (This Period)", str(new_patients)),
        ("CXR Scans Processed", str(scans.count())),
        ("Positive Detections", str(positive)),
        ("Negative Results", str(negative)),
        ("Pending Diagnoses", str(pending)),
    ]

    for label, value in stats:
        p.drawString(80, y, f"{label}:")
        p.drawString(320, y, value)
        y -= 20

    y -= 20

    # Section: Detection Rate
    p.setFont("Helvetica-Bold", 14)
    p.drawString(60, y, "Detection Rate")
    y -= 25

    p.setFont("Helvetica", 12)
    total_diagnosed = positive + negative
    if total_diagnosed > 0:
        rate = (positive / total_diagnosed) * 100
        p.drawString(80, y, f"Positive Rate: {rate:.1f}%")
        y -= 20
        p.drawString(80, y, f"Completed diagnoses: {total_diagnosed}")
    else:
        p.drawString(80, y, "No completed diagnoses in this period.")
    y -= 40

    from django.db.models import Avg, Count
    from django.db.models.functions import TruncMonth

    if config is None:
        config = {'demo': True, 'trends': True, 'ai': True}

    def line(text, heading=False):
        nonlocal y
        if y < (110 if heading else 70):
            p.showPage()
            y = height - 60
        p.setFont("Helvetica-Bold" if heading else "Helvetica", 14 if heading else 11)
        p.drawString(60 if heading else 80, y, text)
        y -= 25 if heading else 18

    if config.get('demo'):
        line("Demographics (Age & Gender)", heading=True)
        patients = Patient.objects.filter(pk__in=scans.values('patient_id'))
        average_age = patients.aggregate(age=Avg('age'))['age']
        line(f"Average age of scanned patients: {average_age:.1f}" if average_age is not None
             else "Average age of scanned patients: unavailable")
        for row in patients.values('gender').annotate(total=Count('pk')).order_by('gender'):
            line(f"{row['gender'] or 'Unspecified gender'}: {row['total']}")
        y -= 10

    if config.get('trends'):
        line("Monthly Trends & Growth", heading=True)
        monthly = (scans.annotate(month=TruncMonth('upload_timestamp')).values('month')
                   .annotate(total=Count('pk')).order_by('month'))
        previous_month = previous_total = None
        for row in monthly:
            month, total = row['month'], row['total']
            month_index = month.year * 12 + month.month
            growth = ""
            if previous_month == month_index - 1:
                growth = f" ({(total / previous_total - 1):+.1%} vs previous month)"
            line(f"{month:%b %Y} scans: {total}{growth}")
            previous_month, previous_total = month_index, total
        if previous_month is None:
            line("No scans in this period.")
        y -= 10

    if config.get('ai'):
        line("AI Confidence Scores", heading=True)
        confidence = diagnoses.filter(detection_result__in=['Positive', 'Negative']).aggregate(
            mean=Avg('model_confidence'), count=Count('model_confidence'))
        if confidence['count']:
            line(f"Mean confidence: {confidence['mean']:.1%}")
            line(f"Scored diagnoses: {confidence['count']}")
        else:
            line("No scored diagnoses in this period.")

    # Footer
    p.setFont("Helvetica-Oblique", 9)
    p.setFillColor(colors.grey)
    p.drawString(60, 40, f"Generated by RespiScan — {date.today().strftime('%Y-%m-%d')}")
    p.drawString(60, 28, "This report is auto-generated and for internal use only.")

    p.showPage()
    p.save()

    buffer.seek(0)
    return buffer.read()


def generate_patient_record(patient):
    from xml.sax.saxutils import escape
    from django.utils import timezone
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

    stream = io.BytesIO()
    doc = SimpleDocTemplate(stream, pagesize=letter, title="Patient record",
                            topMargin=64, bottomMargin=54)
    styles = getSampleStyleSheet()
    styles["Heading2"].textColor = colors.HexColor("#0f766e")
    body = [Paragraph("Patient record", styles["Title"])]

    def field(label, value):
        if value is not None and value != "":
            body.append(Paragraph(f"<b>{label}</b> &nbsp; {escape(str(value))}", styles["BodyText"]))

    body.append(Paragraph("Patient information", styles["Heading2"]))
    for label, value in [("Name", patient.name), ("Patient ID", patient.patient_id),
                         ("Age", patient.age), ("Gender", patient.gender),
                         ("Referring physician", patient.referring_physician),
                         ("Chief complaint", patient.chief_complaint)]:
        field(label, value)
    body.append(Paragraph("Chest X-ray history", styles["Heading2"]))
    for scan in patient.scans.select_related("diagnosis").order_by("-upload_timestamp"):
        body.append(Paragraph(f"Scan {scan.pk} &nbsp; {scan.upload_timestamp.date()}", styles["Heading3"]))
        field("Image", scan.original_filename)
        diagnosis = getattr(scan, "diagnosis", None)
        field("AI result", diagnosis.detection_result if diagnosis else "No result recorded")
        if diagnosis:
            field("Radiologist notes", diagnosis.radiologist_notes)
    if not patient.scans.exists():
        body.append(Paragraph("No X-rays recorded.", styles["BodyText"]))

    def page(canvas, document):
        canvas.setFillColor(colors.HexColor("#115e59"))
        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawString(72, 752, "RespiScan")
        canvas.setFont("Helvetica", 9)
        canvas.drawRightString(540, 752, f"Exported {timezone.localdate().isoformat()}")
        canvas.drawString(72, 32, "Confidential patient record")
        canvas.drawRightString(540, 32, f"Page {document.page}")

    doc.build(body, onFirstPage=page, onLaterPages=page)
    return stream.getvalue()
