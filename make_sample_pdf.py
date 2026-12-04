"""Creates two demo PDFs in sample/ so you can try every feature immediately:
     Operating_Systems_Unit1.pdf   (4 pages: definitions, bullet lists, comparisons)
     Computer_Networks_Unit1.pdf   (2 pages: use together with the first one to test multi-PDF search)
Needs reportlab (listed in requirements.txt)."""
import os
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak

OS_PAGES = [
    ("Unit 1: Introduction to Operating Systems", [
        "An operating system is system software that manages computer hardware and software resources and provides common services for computer programs. It acts as an intermediary between the user and the computer hardware.",
        "The main goals of an operating system are convenience, efficiency and the ability to evolve. Examples include Linux, Windows and macOS.",
        "A kernel is the core component of an operating system. It has complete control over everything in the system and is the first program loaded after the bootloader. The kernel manages memory, CPU scheduling, device drivers and system calls.",
        "A monolithic kernel runs all operating system services in kernel space, which makes it fast but harder to maintain. A microkernel keeps only essential services such as inter-process communication and basic scheduling in kernel space, moving other services to user space.",
    ]),
    ("Processes and Threads", [
        "A process is a program in execution. It includes the program code, its current activity represented by the program counter, the stack, the data section and the heap.",
        "A process moves through several states during its lifetime: new, ready, running, waiting and terminated. The process control block (PCB) stores information about each process such as its state, program counter, CPU registers and memory limits.",
        "A thread is the smallest unit of CPU utilization. Threads within the same process share code, data and open files, but each thread has its own stack and registers.",
        "Advantages of multithreading:",
        "\u2022 Responsiveness: a program keeps running even if part of it is blocked.",
        "\u2022 Resource sharing: threads share the memory and resources of their process.",
        "\u2022 Economy: creating and switching threads is cheaper than processes.",
        "\u2022 Scalability: threads can run in parallel on multiple CPU cores.",
        "Context switching is the procedure of saving the state of the currently running process and loading the saved state of another process. It is pure overhead because the system does no useful work while switching.",
    ]),
    ("CPU Scheduling", [
        "CPU scheduling is the basis of multiprogrammed operating systems. The scheduler selects one process from the ready queue and allocates the CPU to it.",
        "First-Come First-Served (FCFS) scheduling executes processes in the order they arrive. Shortest Job First (SJF) selects the process with the smallest next CPU burst and gives the minimum average waiting time. Round Robin scheduling gives each process a fixed time quantum and is designed for time-sharing systems.",
        "Types of CPU scheduling algorithms:",
        "\u2022 First-Come First-Served (FCFS)",
        "\u2022 Shortest Job First (SJF)",
        "\u2022 Priority scheduling",
        "\u2022 Round Robin (RR)",
    ]),
    ("Deadlock and Memory Management", [
        "Deadlock is a situation in which a set of processes are blocked because each process holds a resource and waits for another resource held by some other process. The four necessary conditions for deadlock are mutual exclusion, hold and wait, no preemption and circular wait.",
        "Virtual memory is a technique that allows the execution of processes that are not completely in main memory. Paging divides physical memory into fixed-size blocks called frames and logical memory into blocks of the same size called pages.",
        "Segmentation divides a program into variable-sized logical units such as the main program, functions and data. Paging suffers from internal fragmentation, while segmentation suffers from external fragmentation.",
    ]),
]

CN_PAGES = [
    ("Unit 1: Computer Networks", [
        "A computer network is a set of computers connected together to share resources and data. The Internet is the largest example of a computer network.",
        "A protocol is a set of rules that governs how data is transmitted and received between devices. TCP and IP are the most important protocols of the Internet.",
        "The OSI model is a reference model that divides network communication into seven layers.",
        "Layers of the OSI model:",
        "\u2022 Physical layer",
        "\u2022 Data link layer",
        "\u2022 Network layer",
        "\u2022 Transport layer",
        "\u2022 Session layer",
        "\u2022 Presentation layer",
        "\u2022 Application layer",
    ]),
    ("Network Devices", [
        "A router is a device that forwards data packets between different networks using IP addresses. A switch connects devices inside the same network and forwards frames using MAC addresses.",
        "A firewall is a security system that monitors and controls incoming and outgoing network traffic based on predefined rules. Bandwidth is the maximum amount of data that can be transmitted over a connection in a given time.",
    ]),
]


def build(filename, pages):
    out = os.path.join("sample", filename)
    styles = getSampleStyleSheet()
    story = []
    for i, (title, paras) in enumerate(pages):
        story += [Paragraph(title, styles["Heading1"]), Spacer(1, 12)]
        for p in paras:
            story += [Paragraph(p, styles["BodyText"]), Spacer(1, 6)]
        if i < len(pages) - 1:
            story.append(PageBreak())
    SimpleDocTemplate(out, pagesize=A4).build(story)
    print("Created", out)


os.makedirs("sample", exist_ok=True)
build("Operating_Systems_Unit1.pdf", OS_PAGES)
build("Computer_Networks_Unit1.pdf", CN_PAGES)
