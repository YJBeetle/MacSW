// mcs lacks an ARM64 target. Retarget only our own IL test executables.
using Mono.Cecil;

class Arm64ProbeTarget
{
    static void Main(string[] paths)
    {
        foreach (string path in paths)
        {
            using (var assembly = AssemblyDefinition.ReadAssembly(path))
            {
                assembly.MainModule.Architecture = TargetArchitecture.ARM64;
                assembly.Write(path + ".arm64.exe");
            }
        }
    }
}
